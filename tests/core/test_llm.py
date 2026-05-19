# tests/core/test_llm.py
# Contract tests for the `core.llm` injection points + call() / call_structured.

from unittest.mock import AsyncMock, MagicMock

import pytest

from core.llm import (
    ChainEntry,
    LLMCallResult,
    _state,
    call,
    call_structured,
    register_llm_event_sink,
    register_observation_sink,
)
from pydantic import BaseModel


def _mock_entry(
    label: str = "test/primary",
    timeout: float = 5.0,
    text: str = "ok",
    *,
    side_effect: BaseException | None = None,
) -> ChainEntry:
    """Build a ChainEntry wrapping a mocked langchain BaseChatModel.

    Replicates the minimum surface `core.llm.call` consumes:
    `model.ainvoke(messages)` → AIMessage-like with `.content` str and
    `.usage_metadata` dict (or absent).
    """
    response = MagicMock()
    response.content = text
    response.usage_metadata = {"input_tokens": 10, "output_tokens": 2}
    model = MagicMock()
    if side_effect is not None:
        model.ainvoke = AsyncMock(side_effect=side_effect)
    else:
        model.ainvoke = AsyncMock(return_value=response)
    return ChainEntry(model=model, label=label, attempt_timeout=timeout)


@pytest.fixture(autouse=True)
def _reset_registrations():
    """Snapshot+restore the three injection-point module globals so each
    test runs against a clean slate without leaking state across cases."""
    saved = (
        _state._observation_sink,
        _state._session_id_provider,
        _state._llm_event_sink,
    )
    _state._observation_sink = None
    _state._session_id_provider = None
    _state._llm_event_sink = None
    try:
        yield
    finally:
        (
            _state._observation_sink,
            _state._session_id_provider,
            _state._llm_event_sink,
        ) = saved


@pytest.mark.asyncio
async def test_call_raises_when_chain_builder_returns_empty():
    """A chain builder returning [] means no backends to try — call must
    raise rather than spin silently."""
    with pytest.raises(RuntimeError):
        await call(
            content="x",
            instruction="y",
            chain_builder=lambda **_: [],
        )


@pytest.mark.asyncio
async def test_observation_sink_is_optional():
    """If no observation sink has been registered, the call must still
    succeed (the Langfuse-not-configured deployment path)."""
    entry = _mock_entry()

    result = await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert isinstance(result, LLMCallResult)
    assert result.text == "ok"


@pytest.mark.asyncio
async def test_call_returns_label_from_entry():
    """`model_label` prefixes the ChainEntry's label with `llm/` so the
    caller (and telemetry consumers) can distinguish core.llm calls from
    the main-agent FallbackAdapter rows."""
    entry = _mock_entry(label="openai/gpt-4.1-mini")

    result = await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert result.model == "llm/openai/gpt-4.1-mini"
    entry.model.ainvoke.assert_awaited_once()


@pytest.mark.asyncio
async def test_chain_falls_through_on_primary_exception():
    """When the primary backend raises, the fallback runs and
    `model_label` reflects the actual backend that produced the result."""
    primary = _mock_entry(
        label="openai/primary", side_effect=RuntimeError("503 from primary")
    )
    fallback = _mock_entry(label="ollama/fallback", text="from fallback")

    result = await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [primary, fallback],
    )

    assert result.text == "from fallback"
    assert result.model == "llm/ollama/fallback"
    primary.model.ainvoke.assert_awaited_once()
    fallback.model.ainvoke.assert_awaited_once()


@pytest.mark.asyncio
async def test_raises_runtime_error_when_every_backend_fails():
    """When every backend fails, raise a stable RuntimeError wrapping the
    last upstream exception on __cause__. Notes attribute the failure to
    the last attempted backend."""
    primary = _mock_entry(
        label="openai/primary", side_effect=RuntimeError("primary down")
    )
    fallback_last = RuntimeError("fallback also down")
    fallback = _mock_entry(label="ollama/fallback", side_effect=fallback_last)

    with pytest.raises(RuntimeError, match="all backends failed") as ei:
        await call(
            content="x" * 100,
            instruction="y",
            chain_builder=lambda **_: [primary, fallback],
        )

    assert ei.value.__cause__ is fallback_last
    notes = "\n".join(getattr(ei.value, "__notes__", []))
    assert "last_attempted=llm/ollama/fallback" in notes


@pytest.mark.asyncio
async def test_observation_sink_receives_llm_prefixed_name():
    """The sink name is `llm:<caller>` — verified explicitly because the
    rename from `sub_agent:*` is the user-visible telemetry change."""
    entry = _mock_entry()
    sink_calls: list[dict] = []

    def _sink(**kwargs):
        sink_calls.append(kwargs)

    register_observation_sink(_sink)

    await call(
        content="x",
        instruction="y",
        caller_name="my_caller",
        chain_builder=lambda **_: [entry],
    )

    assert len(sink_calls) == 1
    assert sink_calls[0]["name"] == "llm:my_caller"
    assert sink_calls[0]["model"].startswith("llm/")


@pytest.mark.asyncio
async def test_llm_event_sink_called_when_session_id_provided():
    """When the caller passes `session_id` and a sink is registered, the
    sink fires with the resolved id. Decoupled from
    `knowledge.session_store` via injection so `core` doesn't close a
    circular dep on `knowledge`."""
    entry = _mock_entry()
    event_calls: list[dict] = []

    def _event_sink(**kwargs):
        event_calls.append(kwargs)

    register_llm_event_sink(_event_sink)

    await call(
        content="x",
        instruction="y",
        session_id="sess-123",
        chain_builder=lambda **_: [entry],
    )

    assert len(event_calls) == 1
    assert event_calls[0]["session_id"] == "sess-123"
    assert event_calls[0]["is_fallback"] is False
    assert event_calls[0]["model_label"].startswith("llm/")


# ---------------------------------------------------------------------------
# call_structured()
# ---------------------------------------------------------------------------


class _ToyCard(BaseModel):
    role: str | None = None
    project: str | None = None


def _mock_structured_entry(
    *,
    label: str = "openai/structured",
    timeout: float = 5.0,
    parsed: BaseModel | None = None,
    raw_content: str = '{"role": "data engineer"}',
    parsing_error: Exception | None = None,
) -> ChainEntry:
    """Build a ChainEntry whose `.with_structured_output(...).ainvoke(...)`
    returns the langchain include_raw=True dict shape:
    `{"raw": AIMessage-like, "parsed": Model | None, "parsing_error": Exception | None}`.
    """
    raw_message = MagicMock()
    raw_message.content = raw_content
    raw_message.usage_metadata = {"input_tokens": 25, "output_tokens": 5}

    runnable = MagicMock()
    runnable.ainvoke = AsyncMock(
        return_value={
            "raw": raw_message,
            "parsed": parsed,
            "parsing_error": parsing_error,
        }
    )

    model = MagicMock()
    model.with_structured_output = MagicMock(return_value=runnable)
    return ChainEntry(model=model, label=label, attempt_timeout=timeout)


@pytest.mark.asyncio
async def test_call_structured_returns_parsed_model_and_result():
    """Happy path: provider returns a parsed schema instance + usage."""
    parsed = _ToyCard(role="data engineer", project="voice agent")
    entry = _mock_structured_entry(parsed=parsed)

    out, metrics = await call_structured(
        content="raw fact text",
        instruction="extract role + project",
        schema=_ToyCard,
        chain_builder=lambda **_: [entry],
    )

    assert isinstance(out, _ToyCard)
    assert out.role == "data engineer"
    assert out.project == "voice agent"
    assert isinstance(metrics, LLMCallResult)
    assert metrics.input_tokens == 25
    assert metrics.output_tokens == 5
    # The model is wrapped via with_structured_output(schema, include_raw=True).
    entry.model.with_structured_output.assert_called_once()


@pytest.mark.asyncio
async def test_call_structured_raises_when_parsed_is_none():
    """Provider returned no structured payload — surface as RuntimeError
    rather than handing back None."""
    entry = _mock_structured_entry(parsed=None)

    with pytest.raises(RuntimeError, match="no parsed payload"):
        await call_structured(
            content="x",
            instruction="y",
            schema=_ToyCard,
            chain_builder=lambda **_: [entry],
        )


@pytest.mark.asyncio
async def test_call_structured_observation_carries_schema_name():
    """The Langfuse observation metadata should include the schema name
    so different structured callers are distinguishable in the UI."""
    parsed = _ToyCard(role="x")
    entry = _mock_structured_entry(parsed=parsed)
    sink_calls: list[dict] = []

    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call_structured(
        content="c",
        instruction="i",
        schema=_ToyCard,
        caller_name="profile_processor",
        chain_builder=lambda **_: [entry],
    )

    assert len(sink_calls) == 1
    assert sink_calls[0]["name"] == "llm:profile_processor"
    assert sink_calls[0]["metadata"] == {"schema": "_ToyCard"}


@pytest.mark.asyncio
async def test_missing_usage_metadata_logs_none():
    """Some Ollama-Cloud backends don't populate usage_metadata; the
    call must succeed and log token counts as None rather than fail."""
    response = MagicMock()
    response.content = "ok"
    # No usage_metadata attribute at all — simulate older/proxied backends.
    del response.usage_metadata
    model = MagicMock()
    model.ainvoke = AsyncMock(return_value=response)
    entry = ChainEntry(model=model, label="proxied/backend", attempt_timeout=5.0)

    result = await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert result.input_tokens is None
    assert result.output_tokens is None
