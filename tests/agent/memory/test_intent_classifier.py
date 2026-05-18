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
