# src/core/llm/__init__.py
# Public API for single-turn LLM calls. Stays free of any direct agent/
# or knowledge/ dependency — those wire in via `_state`'s register_*
# functions at boot (typically `agent.tracing.init()`).
#
# Note on the `register_*` functions below: the canonical wirer is
# `services/agent/src/agent/tracing.py:init()`. That call site imports
# `core.llm` deferred-inside-try by design — see the long comment there
# for the optional-deps + defensive-boot rationale. There is no circular
# import; the deferral is operational, not structural.

from .call import call, call_structured
from .chains import build_sub_agent_chain
from .state import (
    register_llm_event_sink,
    register_observation_sink,
    register_session_id_provider,
    register_sub_agent_call_sink,
)
from .types import ChainEntry, LLMCallResult

__all__ = [
    "ChainEntry",
    "LLMCallResult",
    "build_sub_agent_chain",
    "call",
    "call_structured",
    "register_llm_event_sink",
    "register_observation_sink",
    "register_session_id_provider",
    "register_sub_agent_call_sink",
]
