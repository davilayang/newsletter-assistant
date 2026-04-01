# src/agent/tracing.py
# Langfuse tracing bridge — no-op when keys are not configured.
# All public functions are safe to call unconditionally; they silently
# return None or skip when Langfuse is unavailable.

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
        logger.info("Langfuse tracing enabled — host=%s", _client.base_url)
    except Exception:
        logger.warning(
            "Failed to initialize Langfuse — tracing disabled", exc_info=True
        )
        _client = None


def create_trace(
    session_id: str,
    prompt_n_docstrings_hash: str,
    model_label: str,
) -> Any:
    """Create a Langfuse trace for a voice session. Returns trace or None."""
    if not _client:
        return None
    try:
        return _client.trace(
            id=session_id,
            name="voice-session",
            metadata={
                "prompt_n_docstrings_hash": prompt_n_docstrings_hash,
                "model": model_label,
            },
        )
    except Exception:
        logger.warning("Failed to create Langfuse trace", exc_info=True)
        return None


def span_tool_call(
    trace: Any,
    tool_name: str,
    arguments: str | None,
    result: str | None,
    is_error: bool,
) -> None:
    """Log a tool call as a Langfuse span."""
    if not trace:
        return
    try:
        trace.span(
            name=f"tool:{tool_name}",
            input=arguments,
            output=result[:500] if result else None,
            level="ERROR" if is_error else "DEFAULT",
        )
    except Exception:
        logger.debug("Failed to log tool call span", exc_info=True)


def span_llm_event(
    trace: Any,
    model_label: str,
    is_fallback: bool,
    ttft_ms: float,
    total_ms: float,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Log an LLM call as a Langfuse generation."""
    if not trace:
        return
    try:
        trace.generation(
            name=f"llm:{model_label}",
            model=model_label,
            metadata={"is_fallback": is_fallback, "ttft_ms": ttft_ms},
            usage={"input": input_tokens, "output": output_tokens},
        )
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
