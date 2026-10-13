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


# ── _build_llm reasoning_effort ──────────────────────────────────────────────
# GPT-5.x on /v1/chat/completions rejects `tools` (every voice turn sends
# them) and our non-default temperature unless `reasoning_effort="none"` is
# sent. The LiveKit OpenAI plugin is Chat-Completions-only, so `none` is the
# only path — verified live against gpt-5.6-luna.


def test_build_llm_sends_reasoning_effort_none_for_gpt5() -> None:
    with patch("agent.model_factory.openai.LLM") as mock_llm:
        model_factory._build_llm({"provider": "openai", "model": "gpt-5.6-luna"})
    assert mock_llm.call_args.kwargs["reasoning_effort"] == "none"


def test_build_llm_omits_reasoning_effort_for_non_gpt5() -> None:
    with patch("agent.model_factory.openai.LLM") as mock_llm:
        model_factory._build_llm({"provider": "ollama", "model": "gemma4:31b"})
    assert "reasoning_effort" not in mock_llm.call_args.kwargs


# ── Responses API backends ───────────────────────────────────────────────────
# LiveKit's own docs: "For direct OpenAI platform usage, use
# `openai.responses.LLM()` instead of `openai.LLM()`" — the Responses API is
# the recommended mode. It is also the only surface where a reasoning model can
# call tools: Chat Completions rejects a `tools` payload unless reasoning is
# switched off entirely. A backend opts in by declaring `reasoning_effort` in
# config/models.yaml.


def test_reasoning_effort_backend_uses_responses_class() -> None:
    with patch("agent.model_factory.openai.responses.LLM") as mock_resp:
        model_factory._build_llm(
            {"provider": "openai", "model": "gpt-5.6-luna", "reasoning_effort": "low"}
        )
    assert mock_resp.call_args.kwargs["reasoning"].effort == "low"


def test_eval_build_asks_for_a_reasoning_summary_production_does_not() -> None:
    """Evals read the model's reasoning back to explain a red probe; production
    sends the request unchanged."""
    with patch("agent.model_factory.openai.responses.LLM") as mock_resp:
        model_factory.build_llm_for("primary", reasoning_summary="detailed")
        model_factory.build_llm_for("primary")
    eval_call, prod_call = mock_resp.call_args_list
    assert eval_call.kwargs["reasoning"].summary == "detailed"
    assert "summary" not in prod_call.kwargs["reasoning"].model_fields_set


def test_reasoning_effort_backend_sends_no_temperature() -> None:
    """The Responses API rejects `temperature` at any effort above "none"
    (verified live: 400 `Unsupported parameter: 'temperature' is not supported
    with this model`), so the voice loop's default must not be passed."""
    with patch("agent.model_factory.openai.responses.LLM") as mock_resp:
        model_factory._build_llm(
            {"provider": "openai", "model": "gpt-5.6-luna", "reasoning_effort": "low"}
        )
    assert "temperature" not in mock_resp.call_args.kwargs


def test_backend_without_reasoning_effort_stays_on_chat_completions() -> None:
    with patch("agent.model_factory.openai.LLM") as mock_chat:
        model_factory._build_llm({"provider": "openai", "model": "gpt-4.1-mini"})
    assert mock_chat.called


def test_responses_backend_disables_the_websocket_transport() -> None:
    """The plugin defaults to a websocket transport that fails against
    api.openai.com — every call raised `APIConnectionError: failed to generate
    LLM completion after 4 attempts`, while the same request over HTTP returned
    200 with a normal text/event-stream. Voice turns cannot afford four silent
    retries, so the HTTP path is pinned."""
    with patch("agent.model_factory.openai.responses.LLM") as mock_resp:
        model_factory._build_llm(
            {"provider": "openai", "model": "gpt-5.6-luna", "reasoning_effort": "low"}
        )
    assert mock_resp.call_args.kwargs["use_websocket"] is False


def test_responses_backend_kwargs_bind_to_the_real_plugin_signature() -> None:
    """Patching the plugin with a MagicMock accepts ANY kwarg, so the other
    tests here cannot catch a name that the real class rejects. This binds the
    captured kwargs against the genuine `openai.responses.LLM.__init__`
    signature instead.

    Caught a crash-on-every-session bug: `max_completion_tokens` is the Chat
    Completions name; the Responses class takes `max_output_tokens`, and the
    factory was forwarding the former to both.
    """
    import inspect

    from livekit.plugins import openai as lk_openai

    with patch("agent.model_factory.openai.responses.LLM") as mock_resp:
        model_factory._build_llm(
            {"provider": "openai", "model": "gpt-5.6-luna", "reasoning_effort": "low"}
        )
    sig = inspect.signature(lk_openai.responses.LLM.__init__)
    # raises TypeError if any captured kwarg is not a real parameter
    sig.bind_partial(None, **mock_resp.call_args.kwargs)


def test_chat_completions_backend_kwargs_bind_to_the_real_plugin_signature() -> None:
    import inspect

    from livekit.plugins import openai as lk_openai

    with patch("agent.model_factory.openai.LLM") as mock_chat:
        model_factory._build_llm({"provider": "openai", "model": "gpt-4.1-mini"})
    sig = inspect.signature(lk_openai.LLM.__init__)
    sig.bind_partial(None, **mock_chat.call_args.kwargs)


# ── build_agent_stt ──────────────────────────────────────────────────────────


def test_build_agent_stt_reads_the_configured_model() -> None:
    """Asserts a NON-shipping model so the test cannot pass against a
    hardcoded literal — the shipping value is the string that used to be
    hardcoded in agent.py, so asserting it would prove nothing."""
    with patch.dict(
        model_factory.model_config,
        {"stt": {"provider": "groq", "model": "distil-whisper-large-v3-en"}},
    ):
        with patch("agent.model_factory.groq.STT") as mock_stt:
            model_factory.build_agent_stt()
    assert mock_stt.call_args.kwargs["model"] == "distil-whisper-large-v3-en"


def test_build_agent_stt_preserves_the_identity_livekit_reports() -> None:
    """LiveKit attributes the per-utterance `user_turn` span from the STT
    object's public `.model` / `.provider`. Wrapping the backend in
    stt.FallbackAdapter replaces them with "FallbackAdapter" / "livekit",
    which silently destroys the record of which STT ran. Real plugin, no mock.
    """
    # Dummy key so this runs on a checkout with no GROQ_API_KEY: the plugin
    # raises at construction when it can resolve no key at all.
    with patch.dict(
        model_factory._API_KEYS,
        {"groq": "test-key-not-used", "openai": "test-key-not-used"},
    ):
        stt = model_factory.build_agent_stt()
    assert stt.model == "gpt-transcribe"
    assert stt.provider == "api.openai.com"


def test_build_agent_stt_kwargs_bind_to_the_real_plugin_signature() -> None:
    """A MagicMock-patched plugin accepts any kwarg; the real signature does
    not. Same guard as the LLM backends — a rejected kwarg would crash every
    session on connect, not fail a test."""
    import inspect

    from livekit.plugins import groq as lk_groq

    with patch.dict(
        model_factory.model_config,
        {"stt": {"provider": "groq", "model": "whisper-large-v3-turbo"}},
    ):
        with patch("agent.model_factory.groq.STT") as mock_stt:
            model_factory.build_agent_stt()
    sig = inspect.signature(lk_groq.STT.__init__)
    sig.bind_partial(None, **mock_stt.call_args.kwargs)


def test_build_agent_stt_rejects_an_unknown_provider() -> None:
    with patch.dict(
        model_factory.model_config, {"stt": {"provider": "bogus", "model": "x"}}
    ):
        with pytest.raises(ValueError, match="groq"):
            model_factory.build_agent_stt()


# ── build_agent_stt: openai provider ─────────────────────────────────────────


def test_build_agent_stt_builds_the_configured_openai_model() -> None:
    with patch.dict(
        model_factory.model_config,
        {"stt": {"provider": "openai", "model": "gpt-4o-mini-transcribe"}},
    ):
        with patch("agent.model_factory.openai.STT") as mock_stt:
            model_factory.build_agent_stt()
    assert mock_stt.call_args.kwargs["model"] == "gpt-4o-mini-transcribe"


def test_build_agent_stt_sends_no_prompt_to_openai() -> None:
    """A vocabulary prompt gets echoed back as a transcript on silence —
    10/14 non-speech clips with one, 0/14 without."""
    with patch.dict(
        model_factory.model_config,
        {
            "stt": {
                "provider": "openai",
                "model": "gpt-4o-mini-transcribe",
                "keyterms": ["knowledge queue"],
            }
        },
    ):
        # dummy key: a failure prints call_args, and the real one must not leak
        with patch.dict(model_factory._API_KEYS, {"openai": "test-key-not-used"}):
            with patch("agent.model_factory.openai.STT") as mock_stt:
                model_factory.build_agent_stt()
    assert "prompt" not in mock_stt.call_args.kwargs


def test_build_agent_stt_openai_kwargs_bind_to_the_real_plugin_signature() -> None:
    """A MagicMock accepts any kwarg; the real class does not."""
    import inspect

    from livekit.plugins import openai as lk_openai

    with patch.dict(
        model_factory.model_config,
        {
            "stt": {
                "provider": "openai",
                "model": "gpt-4o-mini-transcribe",
            }
        },
    ):
        with patch("agent.model_factory.openai.STT") as mock_stt:
            model_factory.build_agent_stt()
    sig = inspect.signature(lk_openai.STT.__init__)
    sig.bind_partial(None, **mock_stt.call_args.kwargs)


# ── Kokoro request shape ─────────────────────────────────────────────────────


async def test_kokoro_backend_requests_streamed_pcm(
    tts_cfg: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kokoros streams clause by clause only when asked (`stream: true`, PCM)."""
    from aiohttp import web

    bodies: list[dict] = []

    async def speech(request: web.Request) -> web.Response:
        bodies.append(await request.json())
        return web.Response(body=b"\x00\x00" * 24000, content_type="audio/pcm")

    app = web.Application()
    app.router.add_post("/v1/audio/speech", speech)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    monkeypatch.setenv("TTS_BASE_URL", f"http://127.0.0.1:{port}/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    # Shipped model; other names make the plugin request SSE, which Kokoros lacks.
    monkeypatch.setitem(model_factory.model_config["tts"], "model", "tts-1")
    try:
        with patch("agent.model_factory._local_tts_alive", return_value=True):
            adapter = model_factory.build_agent_tts()
        kokoro = adapter._tts_instances[0]
        frames = [ev async for ev in kokoro.synthesize("Hello there.")]
    finally:
        await runner.cleanup()

    assert bodies[0]["stream"] is True
    assert bodies[0]["response_format"] == "pcm"
    assert frames, "PCM response produced no audio frames"
