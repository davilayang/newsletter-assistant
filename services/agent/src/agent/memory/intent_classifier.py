# src/agent/memory/intent_classifier.py
# Cheap LLM call that maps a user turn into one of six intent labels.
# Drives the response-policy router (memory/response_policy.py).
#
# v1: one classifier call per turn (~50 input tokens, ~5 output). No
# caching — only add a session-scoped cache if latency budget blows.

import logging
import textwrap

from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

Intent = Literal[
    "mechanism", "applicability", "focus", "comparison", "critique", "connection"
]
INTENTS: tuple[str, ...] = (
    "mechanism",
    "applicability",
    "focus",
    "comparison",
    "critique",
    "connection",
)

_FALLBACK_INTENT: Intent = "mechanism"  # safest default — clear explanation


class IntentLabel(BaseModel):
    """Structured-output schema for the per-turn intent classifier."""

    intent: Intent = Field(
        description="The single intent label matching the user's turn"
    )


_CLASSIFIER_INSTRUCTION = textwrap.dedent(
    """\
    Classify the user's voice-agent turn into EXACTLY one of these intents:
    - mechanism: asking how something works / what it is
    - applicability: asking how to use / apply / try it in their own context
    - focus: asking to drill in, prioritise, or narrow scope
    - comparison: asking to compare alternatives / weigh trade-offs
    - critique: pushing back, questioning the claim, looking for weaknesses
    - connection: asking how this relates to other content / prior reading\
    """
)


async def _default_llm_classify(user_text: str) -> str:
    """Default LLM call — routed through `core.llm.call_structured` so the
    response is a parsed `IntentLabel` instance (no manual lowercase /
    strip / vocabulary-check normalisation needed). Uses the dedicated
    `intent_classifier_*` chain from `config/models.yaml` (OpenAI primary
    with a tight timeout, Ollama fallback) so per-turn latency stays
    under the user-felt-response budget."""
    from core.llm import build_intent_classifier_chain, call_structured

    label, _metrics = await call_structured(
        content=user_text,
        instruction=_CLASSIFIER_INSTRUCTION,
        schema=IntentLabel,
        caller_name="intent_classifier",
        temperature=0.0,
        max_completion_tokens=20,
        chain_builder=build_intent_classifier_chain,
    )
    return label.intent


async def classify_turn_intent(
    user_text: str,
    *,
    llm_fn: Callable[[str], Awaitable[str]] = _default_llm_classify,
) -> str:
    """Return one of INTENTS for the given user turn.

    Falls back to `_FALLBACK_INTENT` when the LLM returns a label outside
    the vocabulary (drift, hallucination, malformed output). With
    structured output the Literal schema enforces vocabulary at the
    provider, so this fallback only fires when the classifier path
    itself raises and the caller doesn't supply `llm_fn`."""
    raw = await llm_fn(user_text)
    label = raw.strip().lower()
    if label not in INTENTS:
        logger.info("intent classifier produced %r; falling back", raw)
        return _FALLBACK_INTENT
    return label
