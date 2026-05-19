# src/core/llm/_state.py
# Module-level injection points wired by `agent.tracing.init()` at boot.
# Lives here (not `__init__.py`) so internal helpers can mutate the
# canonical bindings rather than stale re-exports.

from collections.abc import Callable

_observation_sink: Callable[..., None] | None = None
_session_id_provider: Callable[[], str | None] | None = None
_llm_event_sink: Callable[..., None] | None = None


def register_observation_sink(fn: Callable[..., None] | None) -> None:
    """Records each call as an observation on the current turn trace.
    Signature matches `agent.tracing.add_llm_call_observation`."""
    global _observation_sink
    _observation_sink = fn


def register_session_id_provider(fn: Callable[[], str | None] | None) -> None:
    """Fallback for the active session id when callers don't pass one."""
    global _session_id_provider
    _session_id_provider = fn


def register_llm_event_sink(fn: Callable[..., None] | None) -> None:
    """Persists an LLM-usage event (typically
    `knowledge.session_store.append_llm_event`). Decoupled so `core`
    doesn't close a circular dep on `knowledge`."""
    global _llm_event_sink
    _llm_event_sink = fn
