# src/agent/tracing.py
# Langfuse tracing bridge — no-op when keys are not configured.
# All public functions are safe to call unconditionally; they silently
# skip when Langfuse is unavailable.
#
# Uses Langfuse v4 API with explicit parent references (trace_context)
# instead of implicit OTel context propagation, because LiveKit event
# handlers run in different async tasks where contextvars don't propagate.
#
# LLM metrics (latency, tokens) are NOT traced here — LiveKit's own
# OpenTelemetry instrumentation emits llm_request spans automatically.
# We only trace tool calls, which LiveKit does not instrument.

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_client: Any = None  # Langfuse | None


@dataclass
class SessionTrace:
    """Holds IDs needed to parent child spans under the session trace."""

    trace_id: str
    span_id: str
    _agent_span: Any  # LangfuseAgent — the top-level observation


def init() -> None:
    """Initialize the Langfuse client and verify credentials.

    Must be called once at process startup (e.g. in prewarm).
    """
    global _client
    try:
        from core.config import settings

        if not settings.langfuse_public_key or not settings.langfuse_secret_key:
            logger.info("Langfuse keys not set — tracing disabled")
            return

        from langfuse import Langfuse

        _client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_base_url or "https://cloud.langfuse.com",
        )
        if _client.auth_check():
            logger.info(
                "Langfuse tracing enabled — host=%s",
                settings.langfuse_base_url or "https://cloud.langfuse.com",
            )
        else:
            logger.warning("Langfuse auth check failed — tracing disabled")
            _client = None
    except Exception:
        logger.warning(
            "Failed to initialize Langfuse — tracing disabled", exc_info=True
        )
        _client = None


def start_session_trace(
    session_id: str,
    prompt_n_docstrings_hash: str,
    model_label: str,
) -> SessionTrace | None:
    """Start a top-level agent observation for a voice session.

    Uses start_observation (not start_as_current_observation) to avoid
    setting OTel context that would break when end_session_trace is
    called from a different async task (the shutdown callback).

    Returns a SessionTrace with IDs for explicit parenting of child spans,
    or None if Langfuse is not configured.
    """
    if not _client:
        return None
    try:
        agent_span = _client.start_observation(
            name="voice-session",
            as_type="agent",
            metadata={
                "session_id": session_id,
                "prompt_n_docstrings_hash": prompt_n_docstrings_hash,
                "model": model_label,
            },
        )
        return SessionTrace(
            trace_id=agent_span.trace_id,
            span_id=agent_span.id,
            _agent_span=agent_span,
        )
    except Exception:
        logger.warning("Failed to create Langfuse session trace", exc_info=True)
        return None


def end_session_trace(trace: SessionTrace | None) -> None:
    """End the session trace observation."""
    if not trace:
        return
    try:
        trace._agent_span.end()
    except Exception:
        logger.debug("Failed to end Langfuse session trace", exc_info=True)


def _trace_context(trace: SessionTrace) -> dict:
    """Build a trace_context dict for explicit parenting."""
    return {"trace_id": trace.trace_id, "parent_span_id": trace.span_id}


def span_tool_call(
    trace: SessionTrace | None,
    tool_name: str,
    arguments: str | None,
    result: str | None,
    is_error: bool,
) -> None:
    """Log a tool call as a Langfuse tool span, explicitly parented."""
    if not _client or not trace:
        return
    try:
        obs = _client.start_observation(
            trace_context=_trace_context(trace),
            name=tool_name,
            as_type="tool",
            input=arguments,
            level="ERROR" if is_error else "DEFAULT",
        )
        obs.update(output=result[:500] if result else None)
        obs.end()
    except Exception:
        logger.debug("Failed to log tool call span", exc_info=True)


def flush() -> None:
    """Flush pending events to Langfuse. Call on shutdown.

    Note: this is synchronous/blocking. In async contexts, run via
    asyncio.get_event_loop().run_in_executor(None, tracing.flush).
    """
    if not _client:
        return
    try:
        _client.flush()
    except Exception:
        logger.debug("Failed to flush Langfuse", exc_info=True)
