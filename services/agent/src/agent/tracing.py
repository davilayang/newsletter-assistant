# src/agent/tracing.py
# Langfuse tracing bridge — no-op when keys are not configured.
# All public functions are safe to call unconditionally; they silently
# skip when Langfuse is unavailable.
#
# Uses Langfuse v4 API with explicit parent references (trace_context)
# instead of implicit OTel context propagation, because LiveKit event
# handlers run in different async tasks where contextvars don't propagate.

from __future__ import annotations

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
    _ctx_mgr: Any  # context manager to close on shutdown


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
    """Start a top-level agent span for a voice session.

    Returns a SessionTrace with IDs for explicit parenting of child spans,
    or None if Langfuse is not configured.
    """
    if not _client:
        return None
    try:
        ctx_mgr = _client.start_as_current_observation(
            name="voice-session",
            as_type="agent",
            metadata={
                "session_id": session_id,
                "prompt_n_docstrings_hash": prompt_n_docstrings_hash,
                "model": model_label,
            },
        )
        agent_span = ctx_mgr.__enter__()
        return SessionTrace(
            trace_id=agent_span.trace_id,
            span_id=agent_span.id,
            _agent_span=agent_span,
            _ctx_mgr=ctx_mgr,
        )
    except Exception:
        logger.warning("Failed to create Langfuse session trace", exc_info=True)
        return None


def end_session_trace(trace: SessionTrace | None) -> None:
    """Close the session trace context manager."""
    if not trace:
        return
    try:
        trace._ctx_mgr.__exit__(None, None, None)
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


def span_llm_event(
    trace: SessionTrace | None,
    model_label: str,
    is_fallback: bool,
    ttft_ms: float,
    total_ms: float,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Log an LLM call as a Langfuse generation, explicitly parented."""
    if not _client or not trace:
        return
    try:
        obs = _client.start_observation(
            trace_context=_trace_context(trace),
            name=f"llm:{model_label}",
            as_type="generation",
            model=model_label,
            metadata={"is_fallback": is_fallback, "ttft_ms": ttft_ms},
            usage_details={"input": input_tokens, "output": output_tokens},
        )
        obs.update(output=f"duration={total_ms:.0f}ms")
        obs.end()
    except Exception:
        logger.debug("Failed to log LLM generation span", exc_info=True)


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
