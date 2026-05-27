"""Tests for `core.gmail.client` — auth lifecycle hardening.

Covers the new branches: corrupt token.json, refresh-token failure sentinel,
GmailAuthRevoked on non-interactive failure, and the threading.Lock'd
service cache.
"""

import json
import threading
import time

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.gmail import client as gmail_client
from core.gmail.client import GmailAuthRevoked


@pytest.fixture(autouse=True)
def _reset_service_cache():
    """Module-level cache leaks between tests — reset before each one."""
    gmail_client._SERVICE = None
    gmail_client._SERVICE_CREDS = None
    yield
    gmail_client._SERVICE = None
    gmail_client._SERVICE_CREDS = None


@pytest.fixture
def isolated_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect token + credentials + sentinel paths to a tmp dir so tests
    don't touch the real `creds/gmail/` files.

    `settings.paths` is a frozen-dataclass-backed `cached_property`, so
    rather than fight pydantic/dataclass immutability we replace the
    whole `settings` name inside `gmail_client` with a stand-in carrying
    the same paths attributes."""
    creds_dir = tmp_path / "creds" / "gmail"
    creds_dir.mkdir(parents=True)
    token = creds_dir / "token.json"
    credentials = creds_dir / "credentials.json"
    marker = creds_dir / ".refresh_failed"

    fake_paths = MagicMock()
    fake_paths.gmail_token_json = token
    fake_paths.gmail_credentials_json = credentials

    fake_settings = MagicMock()
    fake_settings.paths = fake_paths

    monkeypatch.setattr(gmail_client, "settings", fake_settings)
    monkeypatch.setattr(gmail_client, "_REFRESH_FAILED_MARKER", marker)

    return {"token": token, "credentials": credentials, "marker": marker}


# ── Corrupt token file ──────────────────────────────────────────────────────


def test_corrupt_token_json_is_unlinked_and_reauth_runs(isolated_paths):
    """A malformed token.json shouldn't crash — it should unlink + re-auth."""
    isolated_paths["token"].write_text("{ this is not valid json", encoding="utf-8")

    fake_creds = MagicMock()
    fake_creds.valid = True
    fake_creds.to_json.return_value = '{"refreshed": true}'

    with (
        patch.object(
            gmail_client.Credentials,
            "from_authorized_user_file",
            side_effect=json.JSONDecodeError("expected", "{ bad", 1),
        ),
        patch.object(gmail_client.InstalledAppFlow, "from_client_secrets_file") as flow,
    ):
        flow.return_value.run_local_server.return_value = fake_creds
        result = gmail_client.authenticate(interactive=True)

    assert result is fake_creds
    # The corrupt file was unlinked; the new token written via re-auth.
    assert isolated_paths["token"].read_text(encoding="utf-8") == '{"refreshed": true}'


def test_corrupt_token_value_error_is_caught(isolated_paths):
    """ValueError (not JSONDecodeError) from from_authorized_user_file also handled."""
    isolated_paths["token"].write_text('{"missing": "required"}', encoding="utf-8")

    fake_creds = MagicMock()
    fake_creds.valid = True
    fake_creds.to_json.return_value = "{}"

    with (
        patch.object(
            gmail_client.Credentials,
            "from_authorized_user_file",
            side_effect=ValueError("missing client_id"),
        ),
        patch.object(gmail_client.InstalledAppFlow, "from_client_secrets_file") as flow,
    ):
        flow.return_value.run_local_server.return_value = fake_creds
        # Should not raise.
        gmail_client.authenticate(interactive=True)


# ── Refresh-token failure sentinel ──────────────────────────────────────────


def test_refresh_error_writes_marker(isolated_paths):
    """When refresh() raises RefreshError, a sentinel file is dropped."""
    isolated_paths["token"].write_text('{"placeholder": true}', encoding="utf-8")

    expired_creds = MagicMock()
    expired_creds.expired = True
    expired_creds.valid = False
    expired_creds.refresh_token = "stale-refresh-token"
    expired_creds.refresh.side_effect = gmail_client.RefreshError(
        "token has been expired or revoked"
    )

    with (
        patch.object(
            gmail_client.Credentials,
            "from_authorized_user_file",
            return_value=expired_creds,
        ),
        pytest.raises(GmailAuthRevoked) as ei,
    ):
        gmail_client.authenticate(interactive=False)

    assert isolated_paths["marker"].exists()
    content = isolated_paths["marker"].read_text(encoding="utf-8")
    assert "token has been expired or revoked" in content
    # Error notes should include the marker context.
    assert any(
        "refresh-failed marker" in note for note in getattr(ei.value, "__notes__", [])
    )


def test_successful_authenticate_clears_marker(isolated_paths):
    """After a successful re-auth, the sentinel file is removed."""
    isolated_paths["marker"].write_text("2026-01-01T00:00:00+00:00\nold error\n")

    fake_creds = MagicMock()
    fake_creds.valid = True
    fake_creds.to_json.return_value = "{}"

    with patch.object(
        gmail_client.InstalledAppFlow, "from_client_secrets_file"
    ) as flow:
        flow.return_value.run_local_server.return_value = fake_creds
        gmail_client.authenticate(interactive=True)

    assert not isolated_paths["marker"].exists()


# ── GmailAuthRevoked exception ──────────────────────────────────────────────


def test_non_interactive_with_no_token_raises_gmail_auth_revoked(isolated_paths):
    """No token file + interactive=False → distinct exception class."""
    with pytest.raises(GmailAuthRevoked, match="refresh-token"):
        gmail_client.authenticate(interactive=False)


def test_gmail_auth_revoked_is_runtime_error_subclass():
    """Callers that previously catch RuntimeError still work."""
    assert issubclass(GmailAuthRevoked, RuntimeError)


# ── Service cache + threading.Lock ──────────────────────────────────────────


def test_get_gmail_service_caches_across_calls():
    """Two get_gmail_service() calls return the same instance, only one
    authenticate() is called."""
    fake_creds = MagicMock()
    fake_creds.expired = False
    fake_service = MagicMock(name="gmail-service")

    with (
        patch.object(gmail_client, "authenticate", return_value=fake_creds) as auth,
        patch.object(gmail_client, "build", return_value=fake_service),
    ):
        s1 = gmail_client.get_gmail_service()
        s2 = gmail_client.get_gmail_service()

    assert s1 is s2
    assert auth.call_count == 1


def test_get_gmail_service_rebuilds_when_creds_expired():
    """Cached creds going stale triggers exactly one rebuild on the next call."""
    creds1 = MagicMock(name="creds1")
    creds1.expired = False
    creds2 = MagicMock(name="creds2")
    creds2.expired = False

    with (
        patch.object(
            gmail_client, "authenticate", side_effect=[creds1, creds2]
        ) as auth,
        patch.object(gmail_client, "build") as build,
    ):
        build.side_effect = [MagicMock(name="svc1"), MagicMock(name="svc2")]
        gmail_client.get_gmail_service()
        # Simulate creds expiring after first build.
        creds1.expired = True
        gmail_client.get_gmail_service()

    assert auth.call_count == 2


def test_get_gmail_service_concurrent_callers_share_one_authenticate():
    """Eight threads racing on get_gmail_service() result in a single
    authenticate() call — the lock serialises the rebuild and all
    subsequent callers see the populated cache."""
    fake_creds = MagicMock()
    fake_creds.expired = False
    fake_service = MagicMock(name="svc")

    # Brief sleep inside authenticate() widens the window where multiple
    # threads are blocked on the lock, so a regression that removed the
    # lock would let several through `if _SERVICE is None` simultaneously.
    def _slow_authenticate(interactive=True):
        time.sleep(0.05)
        return fake_creds

    with (
        patch.object(
            gmail_client, "authenticate", side_effect=_slow_authenticate
        ) as auth,
        patch.object(gmail_client, "build", return_value=fake_service),
    ):
        results: list = []
        results_lock = threading.Lock()

        def _runner():
            r = gmail_client.get_gmail_service()
            with results_lock:
                results.append(r)

        threads = [threading.Thread(target=_runner) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        assert not any(t.is_alive() for t in threads), "thread deadlock"

    assert len(results) == 8
    assert all(r is fake_service for r in results)
    assert auth.call_count == 1
