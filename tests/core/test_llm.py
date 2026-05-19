# tests/core/test_llm.py
# Contract tests for the `core.llm` injection points.

from unittest.mock import AsyncMock, MagicMock

import core.llm as core_llm
import pytest

from core.llm import LLMCallResult, call


def _mock_backend(label: str = "test/primary", timeout: float = 5.0):
    """Build a mock LLM instance that satisfies `core.llm.call`'s
    duck-typed expectations (chat() → stream with collect())."""
    response = MagicMock()
    response.text = "ok"
    response.usage = None
    stream = AsyncMock()
    stream.collect = AsyncMock(return_value=response)
    backend = MagicMock()
    backend._label = label
    backend._attempt_timeout = timeout
    backend.chat = MagicMock(return_value=stream)
    return backend


@pytest.fixture(autouse=True)
def _reset_registrations():
    """Snapshot+restore the four injection-point module globals so each
    test runs against a clean slate without leaking state across cases."""
    saved = (
        core_llm._observation_sink,
        core_llm._session_id_provider,
        core_llm._chain_builder,
        core_llm._llm_event_sink,
    )
    core_llm._observation_sink = None
    core_llm._session_id_provider = None
    core_llm._chain_builder = None
    core_llm._llm_event_sink = None
    try:
        yield
    finally:
        (
            core_llm._observation_sink,
            core_llm._session_id_provider,
            core_llm._chain_builder,
            core_llm._llm_event_sink,
        ) = saved


@pytest.mark.asyncio
async def test_call_raises_when_no_chain_builder_registered():
    """Without a registered chain builder AND no kwarg override, `call`
    must raise rather than silently no-op. This is the contract the
    plan-doc made explicit: 'no chain builder → RuntimeError'."""
    with pytest.raises(RuntimeError, match="no chain builder registered"):
        await call(content="anything", instruction="anything")


@pytest.mark.asyncio
async def test_observation_sink_is_optional():
    """If no observation sink has been registered, the call must still
    succeed (the Langfuse-not-configured deployment path)."""
    backend = _mock_backend()
    core_llm.register_chain_builder(lambda **_: [backend])

    result = await call(content="x", instruction="y")

    assert isinstance(result, LLMCallResult)
    assert result.text == "ok"


@pytest.mark.asyncio
async def test_call_uses_registered_chain_builder_by_default():
    """When `chain_builder` kwarg is omitted, the call resolves the
    builder registered via `register_chain_builder`."""
    backend = _mock_backend(label="registered/primary")
    core_llm.register_chain_builder(lambda **_: [backend])

    result = await call(content="x", instruction="y")

    assert result.model == "llm/registered/primary"
    backend.chat.assert_called_once()


@pytest.mark.asyncio
async def test_kwarg_chain_builder_overrides_registered():
    """The per-call `chain_builder` kwarg takes precedence over the
    registered default — required by `memory.intent_classifier` which
    swaps in a tighter-timeout chain per turn."""
    registered_backend = _mock_backend(label="registered/primary")
    override_backend = _mock_backend(label="override/primary")
    core_llm.register_chain_builder(lambda **_: [registered_backend])

    result = await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [override_backend],
    )

    assert result.model == "llm/override/primary"
    override_backend.chat.assert_called_once()
    registered_backend.chat.assert_not_called()


@pytest.mark.asyncio
async def test_observation_sink_receives_llm_prefixed_name():
    """The sink name is `llm:<caller>` — verified explicitly because the
    rename from `sub_agent:*` is the user-visible telemetry change."""
    backend = _mock_backend()
    sink_calls: list[dict] = []

    def _sink(**kwargs):
        sink_calls.append(kwargs)

    core_llm.register_chain_builder(lambda **_: [backend])
    core_llm.register_observation_sink(_sink)

    await call(content="x", instruction="y", caller_name="my_caller")

    assert len(sink_calls) == 1
    assert sink_calls[0]["name"] == "llm:my_caller"
    assert sink_calls[0]["model"].startswith("llm/")


@pytest.mark.asyncio
async def test_llm_event_sink_called_when_session_id_provided():
    """When the caller passes `session_id` and a sink is registered, the
    sink fires with the resolved id. Decoupled from `knowledge.session_store`
    via injection so `core` doesn't close a circular dep on `knowledge`."""
    backend = _mock_backend()
    event_calls: list[dict] = []

    def _event_sink(**kwargs):
        event_calls.append(kwargs)

    core_llm.register_chain_builder(lambda **_: [backend])
    core_llm.register_llm_event_sink(_event_sink)

    await call(content="x", instruction="y", session_id="sess-123")

    assert len(event_calls) == 1
    assert event_calls[0]["session_id"] == "sess-123"
    assert event_calls[0]["is_fallback"] is False
    assert event_calls[0]["model_label"].startswith("llm/")
