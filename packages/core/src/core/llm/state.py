# src/core/llm/state.py
# Module-level injection points wired by `agent.tracing.init()` at boot.
# Sinks live here so the call/invoke modules consume them via getters
# rather than poking at private globals.

from typing import Any, Protocol

__all__ = [
    "LLMEventSink",
    "ObservationSink",
    "SessionIdProvider",
    "SubAgentCallSink",
    "get_llm_event_sink",
    "get_observation_sink",
    "get_session_id",
    "get_sub_agent_call_sink",
    "register_llm_event_sink",
    "register_observation_sink",
    "register_session_id_provider",
    "register_sub_agent_call_sink",
]


class ObservationSink(Protocol):
    """Records a single LLM call as an observation on the current turn trace.
    Production implementation is `agent.tracing.add_llm_call_observation`."""

    def __call__(
        self,
        *,
        name: str,
        instruction: str,
        content: str,
        output: str,
        model: str,
        input_tokens: int | None,
        output_tokens: int | None,
        duration_ms: float,
        trace_id: str | None,
        metadata: dict[str, Any] | None,
    ) -> None:
        ...


class LLMEventSink(Protocol):
    """Persists an LLM-usage event (typically
    `knowledge.session_store.append_llm_event`). Decoupled so `core`
    doesn't close a circular dep on `knowledge`."""

    def __call__(
        self,
        *,
        session_id: str,
        model_label: str,
        is_fallback: bool,
        ttft_ms: float | None,
        total_ms: float,
        input_tokens: int | None,
        output_tokens: int | None,
    ) -> None:
        ...


class SubAgentCallSink(Protocol):
    """Persists a full sub-agent call payload (input + output) to the
    local DB (typically `knowledge.session_store.append_sub_agent_call`).
    Decoupled so `core` doesn't close a circular dep on `knowledge`."""

    def __call__(
        self,
        *,
        session_id: str,
        caller_name: str,
        instruction: str,
        content: str,
        output: str,
        model_label: str,
        is_fallback: bool,
        schema_name: str | None,
        prompt_label: str | None,
        duration_ms: float | None,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_tokens: int | None,
    ) -> None:
        ...


class SessionIdProvider(Protocol):
    """Returns the active session id when callers don't pass one."""

    def __call__(self) -> str | None:
        ...


_observation_sink: ObservationSink | None = None
_session_id_provider: SessionIdProvider | None = None
_llm_event_sink: LLMEventSink | None = None
_sub_agent_call_sink: SubAgentCallSink | None = None


def register_observation_sink(fn: ObservationSink | None) -> None:
    global _observation_sink
    _observation_sink = fn


def register_session_id_provider(fn: SessionIdProvider | None) -> None:
    global _session_id_provider
    _session_id_provider = fn


def register_llm_event_sink(fn: LLMEventSink | None) -> None:
    global _llm_event_sink
    _llm_event_sink = fn


def register_sub_agent_call_sink(fn: SubAgentCallSink | None) -> None:
    global _sub_agent_call_sink
    _sub_agent_call_sink = fn


def get_observation_sink() -> ObservationSink | None:
    return _observation_sink


def get_llm_event_sink() -> LLMEventSink | None:
    return _llm_event_sink


def get_sub_agent_call_sink() -> SubAgentCallSink | None:
    return _sub_agent_call_sink


def get_session_id() -> str | None:
    """Call the registered session-id provider, if any. Returns None when
    no provider is wired or the provider itself returns None."""
    return _session_id_provider() if _session_id_provider is not None else None
