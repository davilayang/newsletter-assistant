# tests/agent/test_model_factory.py

from unittest.mock import MagicMock, patch

import httpx
import pytest

from agent import model_factory

# ── _local_tts_alive ─────────────────────────────────────────────────────────


def test_local_tts_alive_returns_false_for_empty_url() -> None:
    assert model_factory._local_tts_alive("") is False


def test_local_tts_alive_returns_true_on_2xx() -> None:
    fake_response = MagicMock()
    fake_response.is_success = True
    with patch("agent.model_factory.httpx.get", return_value=fake_response) as g:
        assert model_factory._local_tts_alive("http://localhost:3000/v1") is True
    call_url = g.call_args.args[0]
    assert call_url == "http://localhost:3000/v1/audio/voices"


def test_local_tts_alive_strips_trailing_slash() -> None:
    fake_response = MagicMock()
    fake_response.is_success = True
    with patch("agent.model_factory.httpx.get", return_value=fake_response) as g:
        model_factory._local_tts_alive("http://localhost:3000/v1/")
    assert g.call_args.args[0] == "http://localhost:3000/v1/audio/voices"


def test_local_tts_alive_returns_false_on_non_2xx() -> None:
    fake_response = MagicMock()
    fake_response.is_success = False
    with patch("agent.model_factory.httpx.get", return_value=fake_response):
        assert model_factory._local_tts_alive("http://localhost:3000/v1") is False


def test_local_tts_alive_returns_false_on_connect_error() -> None:
    with patch(
        "agent.model_factory.httpx.get",
        side_effect=httpx.ConnectError("connection reset"),
    ):
        assert model_factory._local_tts_alive("http://localhost:3000/v1") is False


def test_local_tts_alive_returns_false_on_timeout() -> None:
    with patch(
        "agent.model_factory.httpx.get",
        side_effect=httpx.ReadTimeout("slow upstream"),
    ):
        assert model_factory._local_tts_alive("http://localhost:3000/v1") is False


def test_local_tts_alive_returns_false_on_oserror() -> None:
    with patch(
        "agent.model_factory.httpx.get",
        side_effect=OSError("network down"),
    ):
        assert model_factory._local_tts_alive("http://localhost:3000/v1") is False


def test_local_tts_alive_returns_false_when_probe_exceeds_walltime_budget(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A slow DNS resolve / hung probe (modelled as a long sleep inside
    httpx.get) must not block the caller longer than the wall-time budget."""
    import time

    monkeypatch.setattr(model_factory, "_TTS_HEALTH_TIMEOUT_S", 0.1)

    def _hang(*_a, **_kw):
        time.sleep(2.0)  # longer than the 0.1s budget
        raise AssertionError("probe should have been cancelled by walltime budget")

    with (
        patch("agent.model_factory.httpx.get", side_effect=_hang),
        caplog.at_level("WARNING", logger="agent.model_factory"),
    ):
        t0 = time.perf_counter()
        result = model_factory._local_tts_alive("http://slow.local/v1")
        elapsed = time.perf_counter() - t0

    assert result is False
    assert elapsed < 1.0, f"wall-time bound violated: {elapsed:.3f}s"
    assert any(
        "wall-time budget" in r.message and "http://slow.local/v1" in r.message
        for r in caplog.records
    ), "timeout warning must surface in stdout for operator diagnosis"


# ── build_agent_tts shape selection ──────────────────────────────────────────


@pytest.fixture
def tts_cfg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin a known TTS config for the duration of the test."""
    monkeypatch.setitem(
        model_factory.model_config,
        "tts",
        {
            "model": "kokoro",
            "voice": "af_heart",
            "base_url": "http://localhost:3000/v1",
        },
    )
    monkeypatch.setitem(
        model_factory.model_config,
        "tts_fallback",
        {"model": "gpt-4o-mini-tts", "voice": "nova"},
    )
    # Ensure no TTS_BASE_URL env override leaks in from the dev shell.
    monkeypatch.delenv("TTS_BASE_URL", raising=False)


def test_build_agent_tts_includes_both_backends_when_kokoro_alive(
    tts_cfg: None,
) -> None:
    with patch("agent.model_factory._local_tts_alive", return_value=True):
        adapter = model_factory.build_agent_tts()
    # FallbackAdapter exposes its constituents via `_tts_instances` in livekit-agents.
    backends = list(getattr(adapter, "_tts_instances", []))
    assert len(backends) == 2


def test_build_agent_tts_skips_kokoro_when_unreachable(
    tts_cfg: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch("agent.model_factory._local_tts_alive", return_value=False),
        caplog.at_level("WARNING", logger="agent.model_factory"),
    ):
        adapter = model_factory.build_agent_tts()
    backends = list(getattr(adapter, "_tts_instances", []))
    assert len(backends) == 1
    assert any(
        "Local TTS server" in r.message and "unreachable" in r.message
        for r in caplog.records
    )


def test_build_agent_tts_uses_env_override_for_health_probe(
    tts_cfg: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TTS_BASE_URL", "http://envoverride:9999/v1")
    with patch("agent.model_factory._local_tts_alive", return_value=True) as probe:
        model_factory.build_agent_tts()
    assert probe.call_args.args[0] == "http://envoverride:9999/v1"
