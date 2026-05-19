# src/core/llm/__init__.py
# Public API for single-turn LLM calls. Stays free of any direct agent/
# or knowledge/ dependency — those wire in via `_state`'s register_*
# functions at boot (typically `agent.tracing.init()`).

from .call import call, call_structured
from .chains import build_intent_classifier_chain, build_sub_agent_chain
from .state import (
    register_llm_event_sink,
    register_observation_sink,
    register_session_id_provider,
)
from .types import ChainEntry, LLMCallResult

__all__ = [
    "ChainEntry",
    "LLMCallResult",
    "build_intent_classifier_chain",
    "build_sub_agent_chain",
    "call",
    "call_structured",
    "register_llm_event_sink",
    "register_observation_sink",
    "register_session_id_provider",
]
