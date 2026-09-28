# tests/core/test_llm.py
# Contract tests for the `core.llm` injection points + call() / call_structured.

from unittest.mock import AsyncMock, MagicMock

import pytest

from core.llm import (
    ChainEntry,
    LLMCallResult,
    call,
    call_structured,
    register_core_llm_call_sink,
    register_llm_event_sink,
    register_observation_sink,
    state,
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
        state._observation_sink,
        state._session_id_provider,
        state._llm_event_sink,
        state._core_llm_call_sink,
    )
    state._observation_sink = None
    state._session_id_provider = None
    state._llm_event_sink = None
    state._core_llm_call_sink = None
    try:
        yield
    finally:
        (
            state._observation_sink,
            state._session_id_provider,
            state._llm_event_sink,
            state._core_llm_call_sink,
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


@pytest.mark.asyncio
async def test_core_llm_call_sink_captures_full_payload():
    """When a session_id resolves AND a core.llm-call sink is registered,
    the sink receives the full call payload (input + output) so the
    replay substrate can reconstruct the exact production call without
    cross-DB joins or wrapper-regex on tool-result rows."""
    entry = _mock_entry(text="extracted markdown")
    rows: list[dict] = []

    register_core_llm_call_sink(lambda **kwargs: rows.append(kwargs))

    await call(
        content="article body",
        instruction="Extract sections.",
        caller_name="extract_content",
        session_id="sess-abc",
        chain_builder=lambda **_: [entry],
    )

    assert len(rows) == 1
    r = rows[0]
    assert r["session_id"] == "sess-abc"
    assert r["caller_name"] == "extract_content"
    assert r["instruction"] == "Extract sections."
    assert r["content"] == "article body"
    assert r["output"] == "extracted markdown"
    assert r["model_label"].startswith("llm/")
    assert r["is_fallback"] is False
    assert r["schema_name"] is None
    assert r["prompt_label"] is None


@pytest.mark.asyncio
async def test_core_llm_call_sink_skipped_without_session_id():
    """No session_id resolvable → sink is silently a no-op. Matches the
    existing `llm_event_sink` gating. Important for daemon-thread regens
    that fire outside any session context."""
    entry = _mock_entry()
    rows: list[dict] = []

    register_core_llm_call_sink(lambda **kwargs: rows.append(kwargs))

    await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert rows == []


@pytest.mark.asyncio
async def test_core_llm_call_sink_records_schema_name_for_structured():
    """`call_structured` passes `extra_observation_metadata={"schema":
    ModelName}` to telemetry — that field must land on the sink as
    `schema_name` so replay can tell structured-output calls from plain
    ones."""
    parsed = _ToyCard(role="data engineer")
    entry = _mock_structured_entry(parsed=parsed)
    rows: list[dict] = []

    register_core_llm_call_sink(lambda **kwargs: rows.append(kwargs))

    await call_structured(
        content="payload",
        instruction="Canonicalise.",
        schema=_ToyCard,
        caller_name="profile_processor",
        session_id="sess-xyz",
        chain_builder=lambda **_: [entry],
    )

    assert len(rows) == 1
    assert rows[0]["schema_name"] == "_ToyCard"


@pytest.mark.asyncio
async def test_core_llm_call_sink_propagates_cached_tokens():
    """Prefix-cache hit signal (OpenAI implicit / Anthropic cache_control)
    rides through to the sink so replay can audit warm-vs-cold per caller."""
    response = MagicMock()
    response.content = "ok"
    response.usage_metadata = {
        "input_tokens": 2000,
        "output_tokens": 50,
        "input_token_details": {"cache_read": 1800},
    }
    model = MagicMock()
    model.ainvoke = AsyncMock(return_value=response)
    entry = ChainEntry(model=model, label="openai/gpt-4.1-mini", attempt_timeout=5.0)

    rows: list[dict] = []
    register_core_llm_call_sink(lambda **kwargs: rows.append(kwargs))

    await call(
        content="x",
        instruction="y",
        session_id="sess-cache",
        chain_builder=lambda **_: [entry],
    )

    assert len(rows) == 1
    assert rows[0]["cached_tokens"] == 1800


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


# ── Prompt-cache-friendly message order (PR #20) ─────────────────────────


_CAPTURED_MESSAGES: list[list] = []


def _capture_entry(label: str = "test/primary", text: str = "ok") -> ChainEntry:
    """Like _mock_entry but captures the messages list passed to ainvoke."""
    response = MagicMock()
    response.content = text
    response.usage_metadata = {"input_tokens": 10, "output_tokens": 2}
    model = MagicMock()

    async def _capture(messages, **_):
        _CAPTURED_MESSAGES.append(messages)
        return response

    model.ainvoke = AsyncMock(side_effect=_capture)
    return ChainEntry(model=model, label=label, attempt_timeout=5.0)


@pytest.fixture(autouse=True)
def _reset_captured_messages():
    _CAPTURED_MESSAGES.clear()
    yield
    _CAPTURED_MESSAGES.clear()


@pytest.mark.asyncio
async def test_call_emits_three_message_cacheable_order():
    """`call()` must build [system(role_preamble), user(content), user(instruction)]
    so OpenAI's prompt cache fires across same-content / different-instruction calls.
    """
    from langchain_core.messages import HumanMessage, SystemMessage

    entry = _capture_entry()
    await call(
        content="ARTICLE BODY",
        instruction="EXTRACT TOPIC CARD",
        chain_builder=lambda **_: [entry],
    )
    msgs = _CAPTURED_MESSAGES[0]
    assert len(msgs) == 3
    assert isinstance(msgs[0], SystemMessage)
    assert isinstance(msgs[1], HumanMessage)
    assert isinstance(msgs[2], HumanMessage)
    assert msgs[1].content == "ARTICLE BODY"
    assert msgs[2].content.endswith("EXTRACT TOPIC CARD")


@pytest.mark.asyncio
async def test_call_role_preamble_is_stable_across_callers():
    """Two calls with DIFFERENT instructions must use the IDENTICAL system preamble.
    This is the cache-key invariant: cross-caller OpenAI cache hits on the preamble.
    """
    entry1 = _capture_entry()
    entry2 = _capture_entry()
    await call(
        content="C",
        instruction="instruction A",
        chain_builder=lambda **_: [entry1],
    )
    await call(
        content="C",
        instruction="instruction B",
        chain_builder=lambda **_: [entry2],
    )
    preamble_a = _CAPTURED_MESSAGES[0][0].content
    preamble_b = _CAPTURED_MESSAGES[1][0].content
    assert preamble_a == preamble_b
    assert len(preamble_a) > 50  # non-trivial — must carry the structural hint


@pytest.mark.asyncio
async def test_call_role_preamble_pinned_snapshot():
    """Snapshot test — guards against accidental edits to the cacheable preamble.
    Any change to _SUB_AGENT_ROLE_PREAMBLE busts every prod OpenAI cache entry
    for sub-agent calls. Bump this snapshot deliberately when the change is intended.
    """
    from core.llm.call import _SUB_AGENT_ROLE_PREAMBLE

    assert _SUB_AGENT_ROLE_PREAMBLE == (
        "You are a sub-agent for a voice-first reading assistant. "
        "You will receive a piece of content in a user message followed "
        "by an instruction in the next user message. Follow the instruction "
        "exactly using only the content provided."
    )


@pytest.mark.asyncio
async def test_call_instruction_carries_reference_prepend():
    """Each call's instruction must be prepended with the content-position reference
    so the LLM anchors on the prior user message even when the instruction body
    is order-neutral.
    """
    entry = _capture_entry()
    await call(
        content="C",
        instruction="raw instruction body",
        chain_builder=lambda **_: [entry],
    )
    third = _CAPTURED_MESSAGES[0][2].content
    assert third.startswith("Use the content in the prior user message")
    assert "raw instruction body" in third


@pytest.mark.asyncio
async def test_call_structured_emits_same_three_message_order():
    """`call_structured` shares the message-build path so it gets the same cache shape."""
    from langchain_core.messages import HumanMessage, SystemMessage

    parsed = _ToyCard(role="x")
    raw_msg = MagicMock()
    raw_msg.content = '{"role": "x"}'
    raw_msg.usage_metadata = {"input_tokens": 10, "output_tokens": 2}

    captured: list = []

    async def _capture_structured(messages, **_):
        captured.append(messages)
        return {"parsed": parsed, "raw": raw_msg, "parsing_error": None}

    runnable = MagicMock()
    runnable.ainvoke = AsyncMock(side_effect=_capture_structured)
    model = MagicMock()
    model.with_structured_output = MagicMock(return_value=runnable)
    entry = ChainEntry(model=model, label="t/p", attempt_timeout=5.0)

    await call_structured(
        content="C",
        instruction="I",
        schema=_ToyCard,
        chain_builder=lambda **_: [entry],
    )
    msgs = captured[0]
    assert len(msgs) == 3
    assert isinstance(msgs[0], SystemMessage)
    assert isinstance(msgs[1], HumanMessage)
    assert isinstance(msgs[2], HumanMessage)
    assert msgs[1].content == "C"
    assert "I" in msgs[2].content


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


# ── Prompt-cache hit surfacing (Langfuse span attribute) ─────────────────


def _entry_with_cache_read(cache_read: int, input_tokens: int = 1200) -> ChainEntry:
    """Mock entry whose usage_metadata carries `input_token_details.cache_read`
    — the langchain-standardised slot OpenAI and Anthropic both populate."""
    response = MagicMock()
    response.content = "ok"
    response.usage_metadata = {
        "input_tokens": input_tokens,
        "output_tokens": 8,
        "input_token_details": {"cache_read": cache_read},
    }
    model = MagicMock()
    model.ainvoke = AsyncMock(return_value=response)
    return ChainEntry(model=model, label="openai/cached", attempt_timeout=5.0)


@pytest.mark.asyncio
async def test_observation_metadata_includes_cached_tokens_and_pct():
    """`cache_read` from `usage_metadata.input_token_details` lands on the
    observation as `cached_tokens` + `cache_hit_pct` so the Langfuse span
    can be queried for warm vs cold sub-agent calls — load-bearing
    evidence for PR #335's cache-friendly message order."""
    entry = _entry_with_cache_read(cache_read=900, input_tokens=1200)
    sink_calls: list[dict] = []
    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert len(sink_calls) == 1
    meta = sink_calls[0]["metadata"]
    assert meta["cached_tokens"] == 900
    assert meta["cache_hit_pct"] == 75.0


@pytest.mark.asyncio
async def test_observation_sink_receives_cached_tokens_as_an_argument():
    """Metadata is displayed, not priced. The cached count has to reach the
    sink as its own argument so the tracing layer can put it in the
    observation's `usage_details`, where Langfuse computes cost from it."""
    entry = _entry_with_cache_read(cache_read=900, input_tokens=1200)
    sink_calls: list[dict] = []
    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert sink_calls[0]["cached_tokens"] == 900


@pytest.mark.asyncio
async def test_observation_metadata_omits_cache_keys_when_absent():
    """No `input_token_details` from the provider (Ollama, older backends) →
    don't synthesise zero — leave the keys off so dashboards distinguish
    unsupported from miss."""
    entry = _mock_entry()  # usage_metadata has no input_token_details
    sink_calls: list[dict] = []
    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    assert len(sink_calls) == 1
    assert sink_calls[0]["metadata"] is None


@pytest.mark.asyncio
async def test_zero_cached_tokens_emits_zero_hit_pct():
    """Legitimate cache miss (provider reports `cache_read=0`) is NOT the
    same as an unsupported backend. Both keys must surface, with
    `cache_hit_pct=0.0` — dashboards distinguish "0% hit" from "no data"
    by key presence."""
    entry = _entry_with_cache_read(cache_read=0, input_tokens=1200)
    sink_calls: list[dict] = []
    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    meta = sink_calls[0]["metadata"]
    assert meta["cached_tokens"] == 0
    assert meta["cache_hit_pct"] == 0.0


@pytest.mark.asyncio
async def test_out_of_bounds_cache_read_omits_hit_pct():
    """`cache_read > input_tokens` is impossible from real providers but
    possible from a buggy proxy or test mock. Surface the raw
    `cached_tokens` so the anomaly is queryable, but skip `cache_hit_pct`
    so the dashboard doesn't silently show a >100% reading."""
    entry = _entry_with_cache_read(cache_read=1500, input_tokens=1200)
    sink_calls: list[dict] = []
    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call(
        content="x",
        instruction="y",
        chain_builder=lambda **_: [entry],
    )

    meta = sink_calls[0]["metadata"]
    assert meta["cached_tokens"] == 1500
    assert "cache_hit_pct" not in meta


@pytest.mark.asyncio
async def test_cached_tokens_merged_with_structured_schema_metadata():
    """`call_structured` already attaches `{"schema": ...}` metadata; cache
    keys must merge cleanly rather than overwrite it."""
    parsed = _ToyCard(role="x")
    raw_message = MagicMock()
    raw_message.content = '{"role": "x"}'
    raw_message.usage_metadata = {
        "input_tokens": 200,
        "output_tokens": 4,
        "input_token_details": {"cache_read": 100},
    }
    runnable = MagicMock()
    runnable.ainvoke = AsyncMock(
        return_value={"raw": raw_message, "parsed": parsed, "parsing_error": None}
    )
    model = MagicMock()
    model.with_structured_output = MagicMock(return_value=runnable)
    entry = ChainEntry(model=model, label="openai/structured", attempt_timeout=5.0)

    sink_calls: list[dict] = []
    register_observation_sink(lambda **kwargs: sink_calls.append(kwargs))

    await call_structured(
        content="c",
        instruction="i",
        schema=_ToyCard,
        chain_builder=lambda **_: [entry],
    )

    meta = sink_calls[0]["metadata"]
    assert meta["schema"] == "_ToyCard"
    assert meta["cached_tokens"] == 100
    assert meta["cache_hit_pct"] == 50.0
