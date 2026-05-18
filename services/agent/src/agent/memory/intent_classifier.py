# src/agent/memory/intent_classifier.py
# Cheap LLM call that maps a user turn into one of six intent labels.
# Drives the response-policy router (memory/response_policy.py).
#
# v1: one classifier call per turn (~50 input tokens, ~5 output). No
# caching — only add a session-scoped cache if latency budget blows.

import logging
import textwrap

from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

INTENTS: tuple[str, ...] = (
    "mechanism",
    "applicability",
    "focus",
    "comparison",
    "critique",
    "connection",
)

_FALLBACK_INTENT = "mechanism"  # safest default — clear explanation

_CLASSIFIER_INSTRUCTION = textwrap.dedent(
    """\
    Classify the user's voice-agent turn into EXACTLY one of these intents:
    - mechanism: asking how something works / what it is
    - applicability: asking how to use / apply / try it in their own context
    - focus: asking to drill in, prioritise, or narrow scope
    - comparison: asking to compare alternatives / weigh trade-offs
    - critique: pushing back, questioning the claim, looking for weaknesses
    - connection: asking how this relates to other content / prior reading
    Output ONLY the lowercase label. No prose, no punctuation.\
    """
)


async def _default_llm_classify(user_text: str) -> str:
    """Default LLM call — routed through `sub_agent_call` but using the
    dedicated `intent_classifier_*` chain from `config/models.yaml`
    (OpenAI primary with a tight timeout, Ollama fallback). Per-turn
    latency budget is tight; the sub-agent chain (long timeouts sized
    for article extraction) would bleed into user-felt response time.

    Lazily imports `agent.sub_agent` so this module stays import-cycle
    free."""
    from agent.model_factory import build_intent_classifier_chain
    from agent.sub_agent import sub_agent_call

    result = await sub_agent_call(
        content=user_text,
        instruction=_CLASSIFIER_INSTRUCTION,
        caller_name="intent_classifier",
        temperature=0.0,
        max_completion_tokens=10,
        chain_builder=build_intent_classifier_chain,
    )
    return result.text


async def classify_turn_intent(
    user_text: str,
    *,
    llm_fn: Callable[[str], Awaitable[str]] = _default_llm_classify,
) -> str:
    """Return one of INTENTS for the given user turn.

    Falls back to `_FALLBACK_INTENT` when the LLM returns a label outside
    the vocabulary (drift, hallucination, malformed output)."""
    raw = await llm_fn(user_text)
    label = raw.strip().lower()
    if label not in INTENTS:
        logger.info("intent classifier produced %r; falling back", raw)
        return _FALLBACK_INTENT
    return label
