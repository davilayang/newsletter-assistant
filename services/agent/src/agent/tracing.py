# src/agent/tracing.py
# Langfuse tracing bridge — no-op when keys are not configured.
# All public functions are safe to call unconditionally; they silently
# return None or skip when Langfuse is unavailable.
#
# Uses Langfuse v4 API (OpenTelemetry-based, context manager pattern).

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_client: Any = None  # Langfuse | None


def init() -> None:
    """Initialize the Langfuse client if keys are configured."""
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
) -> Any:
    """Start a top-level agent observation for a voice session.

    Returns a context manager (entered). The caller should store it and
    call end_session_trace() on shutdown to close it properly.
    Returns None if Langfuse is not configured.
    """
    if not _client:
        return None
    try:
        from langfuse import propagate_attributes

        # Propagate session_id and metadata to all nested observations
        _propagate_ctx = propagate_attributes(
            session_id=session_id,
            metadata={
                "prompt_n_docstrings_hash": prompt_n_docstrings_hash,
                "model": model_label,
            },
        )
        _propagate_ctx.__enter__()

        ctx_mgr = _client.start_as_current_observation(
            name="voice-session",
            as_type="agent",
            metadata={
                "session_id": session_id,
                "prompt_n_docstrings_hash": prompt_n_docstrings_hash,
                "model": model_label,
            },
        )
        trace = ctx_mgr.__enter__()
        # Store context managers for cleanup
        trace._langfuse_ctx_mgr = ctx_mgr
        trace._langfuse_propagate_ctx = _propagate_ctx
        return trace
    except Exception:
        logger.warning("Failed to create Langfuse trace", exc_info=True)
        return None


def end_session_trace(trace: Any) -> None:
    """End the session trace and its context managers."""
    if not trace:
        return
    try:
        ctx_mgr = getattr(trace, "_langfuse_ctx_mgr", None)
        if ctx_mgr:
            ctx_mgr.__exit__(None, None, None)
        propagate_ctx = getattr(trace, "_langfuse_propagate_ctx", None)
        if propagate_ctx:
            propagate_ctx.__exit__(None, None, None)
    except Exception:
        logger.debug("Failed to end Langfuse trace", exc_info=True)


def span_tool_call(
    tool_name: str,
    arguments: str | None,
    result: str | None,
    is_error: bool,
) -> None:
    """Log a tool call as a Langfuse tool span.

    Automatically nests under the current active observation (the session trace).
    """
    if not _client:
        return
    try:
        with _client.start_as_current_observation(
            name=tool_name,
            as_type="tool",
            input=arguments,
            level="ERROR" if is_error else "DEFAULT",
        ) as span:
            span.update(output=result[:500] if result else None)
    except Exception:
        logger.debug("Failed to log tool call span", exc_info=True)


def span_llm_event(
    model_label: str,
    is_fallback: bool,
    ttft_ms: float,
    total_ms: float,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Log an LLM call as a Langfuse generation.

    Automatically nests under the current active observation (the session trace).
    """
    if not _client:
        return
    try:
        with _client.start_as_current_observation(
            name=f"llm:{model_label}",
            as_type="generation",
            model=model_label,
            metadata={"is_fallback": is_fallback, "ttft_ms": ttft_ms},
            usage_details={"input": input_tokens, "output": output_tokens},
        ) as gen:
            gen.update(output=f"duration={total_ms:.0f}ms")
    except Exception:
        logger.debug("Failed to log LLM generation span", exc_info=True)


def flush() -> None:
    """Flush pending events to Langfuse. Call on shutdown."""
    if not _client:
        return
    try:
        _client.flush()
    except Exception:
        logger.debug("Failed to flush Langfuse", exc_info=True)
