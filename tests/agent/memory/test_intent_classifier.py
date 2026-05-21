# tests/agent/memory/test_intent_classifier.py

import pytest


@pytest.mark.parametrize(
    "intent",
    [
        "mechanism",
        "applicability",
        "focus",
        "comparison",
        "critique",
        "connection",
    ],
)
@pytest.mark.asyncio
async def test_classify_turn_intent_returns_label(intent: str) -> None:
    """With the LLM stubbed to a label, classify_turn_intent returns it."""
    from agent.memory.intent_classifier import classify_turn_intent

    async def _stub(text: str) -> str:
        return intent

    out = await classify_turn_intent("anything", llm_fn=_stub)
    assert out == intent


@pytest.mark.asyncio
async def test_classify_turn_intent_unknown_label_falls_back() -> None:
    """If the LLM returns something outside the vocab, fall back to 'mechanism'
    (safest default — the agent gives a clear explanation)."""
    from agent.memory.intent_classifier import classify_turn_intent

    async def _stub(text: str) -> str:
        return "totally invented label"

    out = await classify_turn_intent("?", llm_fn=_stub)
    assert out == "mechanism"


@pytest.mark.asyncio
async def test_classify_turn_intent_strips_whitespace_and_lowercases() -> None:
    from agent.memory.intent_classifier import classify_turn_intent

    async def _stub(text: str) -> str:
        return "  APPLICABILITY  \n"

    assert await classify_turn_intent("?", llm_fn=_stub) == "applicability"


def _baresting_runtime_error(bare: str) -> RuntimeError:
    """Build the exact exception shape `call_structured` raises when
    langchain's `with_structured_output` parser receives a bare-but-valid
    INTENT string instead of `{"intent": "..."}`. Reproduced from the
    Ollama fallback path: ValidationError with `type=json_invalid` and
    `input` carrying the bare string."""
    from typing import Literal

    from pydantic import BaseModel, Field, ValidationError

    class _Schema(BaseModel):
        intent: Literal[
            "mechanism",
            "applicability",
            "focus",
            "comparison",
            "critique",
            "connection",
        ] = Field()

    try:
        _Schema.model_validate_json(bare)
    except ValidationError as ve:
        runtime = RuntimeError(
            "llm.call_structured: backend returned no parsed payload for "
            "schema IntentLabel"
        )
        runtime.__cause__ = ve
        return runtime
    raise AssertionError(f"expected ValidationError for bare {bare!r}")


@pytest.mark.parametrize("bare", ["applicability", "critique", "focus"])
@pytest.mark.asyncio
async def test_default_llm_classify_recovers_bare_valid_intent(
    bare: str, caplog
) -> None:
    """When `call_structured` raises RuntimeError chained from a
    ValidationError whose `input` is a bare-but-valid INTENT value
    (the Ollama fallback's dominant failure mode, ~72% of calls per the
    2026-05-21 probe), `_default_llm_classify` should accept the value
    and log a WARNING — not propagate the RuntimeError up to
    `inject_response_policy_for_turn`'s silent `mechanism` fallback."""
    import logging

    from unittest.mock import patch

    from agent.memory import intent_classifier

    err = _baresting_runtime_error(bare)

    async def _raise(*args, **kwargs):
        raise err

    with patch.object(
        intent_classifier,
        "_default_llm_classify",
        wraps=intent_classifier._default_llm_classify,
    ):
        with patch("core.llm.call_structured", side_effect=_raise):
            with caplog.at_level(
                logging.WARNING, logger="agent.memory.intent_classifier"
            ):
                result = await intent_classifier._default_llm_classify("anything")

    assert result == bare
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "bare" in r.getMessage().lower() for r in warnings
    ), f"expected a WARNING mentioning 'bare'; got: {[r.getMessage() for r in warnings]}"


@pytest.mark.asyncio
async def test_default_llm_classify_recovers_when_validation_error_only_in_context() -> None:
    """If a RuntimeError has both `__cause__` and `__context__` set, and
    the ValidationError lives only under `__context__`, a single-branch
    walk would miss it. This shape can arise when an exception is
    raised while handling another without `from`, then later re-wrapped
    with `from`. DFS over both branches plus the `seen` set must find
    it."""
    from typing import Literal
    from unittest.mock import patch

    from agent.memory import intent_classifier
    from pydantic import BaseModel, Field, ValidationError

    class _Schema(BaseModel):
        intent: Literal[
            "mechanism",
            "applicability",
            "focus",
            "comparison",
            "critique",
            "connection",
        ] = Field()

    try:
        _Schema.model_validate_json("connection")
    except ValidationError as ve:
        validation_error = ve

    inner = RuntimeError("inner wrapper")
    inner.__context__ = validation_error
    inner.__cause__ = TimeoutError("unrelated decoy on __cause__")

    outer = RuntimeError("llm.call_structured: backend returned no parsed payload ...")
    outer.__cause__ = inner

    async def _raise(*args, **kwargs):
        raise outer

    with patch("core.llm.call_structured", side_effect=_raise):
        result = await intent_classifier._default_llm_classify("anything")

    assert result == "connection"


@pytest.mark.asyncio
async def test_default_llm_classify_propagates_non_bare_failures() -> None:
    """A RuntimeError without a bare-valid ValidationError in its cause
    chain should still propagate. The wrap+parse fallback must only
    catch the specific recoverable failure mode — genuine
    timeouts / 500s / refusals still surface as RuntimeError so
    `inject_response_policy_for_turn`'s `mechanism` fallback fires for
    a real reason, not silent corruption."""
    from unittest.mock import patch

    from agent.memory import intent_classifier

    err = RuntimeError("llm.call_structured: backend returned no parsed payload ...")
    err.__cause__ = TimeoutError("attempt timed out")

    async def _raise(*args, **kwargs):
        raise err

    with patch("core.llm.call_structured", side_effect=_raise):
        with pytest.raises(RuntimeError):
            await intent_classifier._default_llm_classify("anything")
