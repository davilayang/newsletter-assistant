# src/agent/memory/__init__.py
# Public API for the memory sub-package.

from .connections import ConnectionResult, find_connections
from .context import (
    build_chat_context,
    compose_lens_message,
    end_session_and_summarize,
    inject_per_turn,
    select_facts_for_lens,
)
from .identity import Identity, build_l1_strip, resolve_identity
from .lenses import Lens, get_default_lens, load_lenses, pick_lens

__all__ = [
    "build_chat_context",
    "compose_lens_message",
    "end_session_and_summarize",
    "inject_per_turn",
    "select_facts_for_lens",
    "Identity",
    "build_l1_strip",
    "resolve_identity",
    "Lens",
    "load_lenses",
    "pick_lens",
    "get_default_lens",
    "ConnectionResult",
    "find_connections",
]
