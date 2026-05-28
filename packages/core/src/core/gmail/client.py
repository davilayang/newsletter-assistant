# src/core/gmail/client.py
# Set up connection to Gmail API

import json
import logging
import threading

from datetime import datetime, timezone
from typing import Any, Final

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from core.config import settings

logger = logging.getLogger(__name__)


# Minimum scopes for Gmail read + send
# https://developers.google.com/workspace/gmail/api/auth/scopes
SCOPES: Final[tuple[str, ...]] = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
)

# Sentinel file written when the OAuth refresh token has been revoked. Lets
# the operator notice via `ls creds/gmail/` or future health-checks rather
# than only by reading log lines. Cleared on the next successful re-auth.
_REFRESH_FAILED_MARKER = settings.paths.creds / "gmail" / ".refresh_failed"

# Module-level service cache + lock. Concurrent callers (multiple agent
# tools, background threads) used to each call `authenticate()`, each
# refresh the token, and each write `token.json` — the last write wins,
# clobbering newer tokens. The lock serialises rebuilds; the cached
# service reuses an already-valid Credentials object across calls.
_SERVICE: Any = None
_SERVICE_CREDS: Credentials | None = None
_SERVICE_LOCK = threading.Lock()


class GmailAuthRevoked(RuntimeError):
    """Raised when Gmail OAuth credentials are absent or unrefreshable and
    we're running non-interactively (server / agent). Distinct from generic
    `RuntimeError` so upstream callers can pattern-match without parsing
    error strings."""


def _mark_refresh_failed(reason: str) -> None:
    """Drop a sentinel file recording when + why the refresh-token broke.
    Fail-soft on OSError so a crashed write doesn't mask the underlying auth
    error."""
    try:
        _REFRESH_FAILED_MARKER.parent.mkdir(parents=True, exist_ok=True)
        _REFRESH_FAILED_MARKER.write_text(
            f"{datetime.now(timezone.utc).isoformat()}\n{reason}\n",
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("Could not write refresh-failed marker: %s", exc)


def _clear_refresh_failed() -> None:
    """Remove the sentinel file once auth recovers."""
    try:
        _REFRESH_FAILED_MARKER.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not clear refresh-failed marker: %s", exc)


def _read_refresh_failed_context() -> str:
    """Return the marker file's contents (one-line summary), or empty
    string when no marker is present."""
    try:
        if _REFRESH_FAILED_MARKER.exists():
            return _REFRESH_FAILED_MARKER.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def authenticate(interactive: bool = True) -> Credentials:
    """Load or obtain Gmail OAuth credentials.

    Args:
        interactive: If True, opens a browser for re-auth when needed.
                     If False, raises GmailAuthRevoked instead (safe for
                     agent / server sessions).
    """
    token_file = settings.paths.gmail_token_json
    credentials_file = settings.paths.gmail_credentials_json
    creds: Credentials | None = None

    if token_file.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            logger.warning(
                "Gmail token at %s is corrupt (%s); unlinking and falling through to re-auth.",
                token_file,
                exc,
            )
            token_file.unlink(missing_ok=True)
            creds = None
        else:
            if creds.expired:
                logger.info(
                    "Gmail OAuth token expired (refresh_token=%s)",
                    bool(creds.refresh_token),
                )

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                # Refresh token is dead. Drop a sentinel so the next
                # surface (this exception, a health-check, an operator
                # ls) carries the original timestamp + cause.
                logger.error("Gmail refresh token invalid: %s", exc)
                _mark_refresh_failed(str(exc))
                token_file.unlink(missing_ok=True)
                creds = None

        if not creds or not creds.valid:
            if not interactive:
                marker = _read_refresh_failed_context()
                err = GmailAuthRevoked(
                    "Gmail credentials are missing or expired. "
                    "Run `uv run poe refresh-token` locally to re-authenticate."
                )
                if marker:
                    err.add_note(f"refresh-failed marker:\n{marker}")
                raise err
            flow = InstalledAppFlow.from_client_secrets_file(
                str(credentials_file), SCOPES
            )
            creds = flow.run_local_server(port=0)  # type: ignore[assignment]

        with token_file.open("w") as f:
            f.write(creds.to_json())  # type: ignore[union-attr]

        # Auth recovered — clear the marker so the next health-check sees green.
        _clear_refresh_failed()

    return creds  # type: ignore[return-value]


def get_gmail_service(interactive: bool = True) -> Any:
    """Build and return an authenticated Gmail API service client.

    Returns a `googleapiclient.discovery.Resource`; the google-api-python-client
    library doesn't ship type stubs so the annotation is `Any`.

    Module-level cache + threading lock: concurrent callers share one
    service. Rebuild happens only when there's no cache yet or the cached
    credentials have expired in memory.
    """
    global _SERVICE, _SERVICE_CREDS
    with _SERVICE_LOCK:
        if _SERVICE is None or _SERVICE_CREDS is None or _SERVICE_CREDS.expired:
            creds = authenticate(interactive=interactive)
            _SERVICE = build("gmail", "v1", credentials=creds, cache_discovery=False)
            _SERVICE_CREDS = creds
        return _SERVICE


if __name__ == "__main__":
    # Run this directly to (re-)authenticate before starting the agent:
    #   uv run python -m core.gmail.client
    authenticate(interactive=True)
    print("Gmail authentication successful. token.json updated.")
