# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Owns: sub_agent_call (raw LLM call).
# LLM events are logged to sessions.db alongside the main agent's metrics.

import asyncio
import logging
import time

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from knowledge import session_store
from livekit.agents import llm
from opentelemetry import trace as otel_trace

from . import tracing
from .model_factory import build_sub_agent_chain

_tracer = otel_trace.get_tracer("newsletter-agent")


@dataclass
class SubAgentResult:
    """Result from a sub-agent LLM call, carrying text and metrics."""

    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: float

    def metrics_suffix(self) -> str:
        """Format metrics as a compact string for embedding in tool results."""
        parts = [f"model={self.model}"]
        if self.input_tokens is not None:
            parts.append(f"in={self.input_tokens}")
        if self.output_tokens is not None:
            parts.append(f"out={self.output_tokens}")
        parts.append(f"ms={self.duration_ms:.0f}")
        return f"[sub_agent: {', '.join(parts)}]"


logger = logging.getLogger(__name__)


async def sub_agent_call(
    content: str,
    instruction: str,
    *,
    caller_name: str = "unknown",
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
    session_id: str | None = None,
    chain_builder: Callable[..., list[Any]] | None = None,
) -> SubAgentResult:
    """Make a standalone LLM call to process content outside the main ChatContext.

    Creates a fresh ChatContext with the instruction as system message and
    content as user message, then iterates the sub-agent backend chain
    (primary → fallback) until one succeeds. The result never enters the
    main agent's context.

    LLM usage is logged to the llm_events table (sessions.db) with a
    ``sub_agent/<provider>/<model>`` label identifying the *actual* backend
    that answered, and ``is_fallback=True`` if a non-primary backend won.
    Same identification appears in the Langfuse observation.

    Args:
        content: The text to process (article, transcript, etc.).
        instruction: System prompt for the sub-agent LLM.
        temperature: LLM sampling temperature. Lower = more factual.
        max_completion_tokens: Max output tokens for the response.
        session_id: Session to log LLM event against. Falls back to
            the active tracing session if not provided.

    Returns:
        SubAgentResult with the LLM response text and metrics.
    """
    logger.info(
        "sub_agent_call: starting — %d chars content, %d chars instruction",
        len(content),
        len(instruction),
    )
    start = time.perf_counter()

    with _tracer.start_as_current_span("sub_agent_extraction") as span:
        span.set_attribute("langfuse.observation.type", "span")
        span.set_attribute("sub_agent.content_length", len(content))
        span.set_attribute("sub_agent.instruction_length", len(instruction))
        span.set_attribute("sub_agent.max_completion_tokens", max_completion_tokens)

        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(role="system", content=instruction)
        chat_ctx.add_message(role="user", content=content)

        # Manual chain iteration (not FallbackAdapter) so telemetry knows
        # which backend actually answered. Callers can substitute a
        # different chain (e.g. the intent classifier uses a smaller-model,
        # tight-timeout chain to keep per-turn latency low).
        builder = chain_builder or build_sub_agent_chain
        chain = builder(
            temperature=temperature, max_completion_tokens=max_completion_tokens
        )

        response = None
        model_label = "sub_agent/unknown"
        is_fallback = False
        last_exc: Exception | None = None
        attempt_label = "sub_agent/unknown"

        for idx, llm_instance in enumerate(chain):
            attempt_label = f"sub_agent/{getattr(llm_instance, '_label', 'unknown')}"
            timeout_s = float(llm_instance._attempt_timeout)  # type: ignore[attr-defined]
            stream = llm_instance.chat(chat_ctx=chat_ctx)
            try:
                response = await asyncio.wait_for(stream.collect(), timeout=timeout_s)
                model_label = attempt_label
                is_fallback = idx > 0
                if is_fallback:
                    logger.info(
                        "sub_agent_call: %s used after %d primary failure(s)",
                        attempt_label,
                        idx,
                    )
                break
            except asyncio.TimeoutError as exc:
                last_exc = exc
                logger.warning(
                    "sub_agent_call: %s timed out after %.0fs",
                    attempt_label,
                    timeout_s,
                )
                # Release the cancelled stream's connection.
                # wait_for cancels the task internally (CancelledError), then
                # re-raises TimeoutError to us. aclose() awaits _metrics_task,
                # which is already in a cancelled state, so it always raises
                # CancelledError here — not TimeoutError. Expected; swallow it.
                try:
                    await stream.aclose()
                except (Exception, asyncio.CancelledError) as close_exc:
                    logger.warning(
                        "sub_agent_call: %s stream cleanup raised %s after %.0fs timeout (expected)",
                        attempt_label,
                        type(close_exc).__name__,
                        timeout_s,
                    )
            # CancelledError is intentionally NOT caught — caller cancellation
            # (e.g. user interrupts the agent mid-fetch) aborts the chain
            # immediately rather than trying every backend.
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "sub_agent_call: %s failed: %s",
                    attempt_label,
                    exc,
                    exc_info=True,
                )

        span.set_attribute("sub_agent.model", model_label)

        if response is None:
            # Every backend failed; wrap the last failure in a stable type so
            # callers can `except RuntimeError` instead of pattern-matching
            # against whichever upstream type (TimeoutError, httpx.HTTPError…)
            # the final backend produced. Original exception is on __cause__.
            assert last_exc is not None  # build_sub_agent_chain guarantees non-empty
            note_session = session_id or tracing._session_id or "unknown"
            err = RuntimeError("sub_agent: all backends failed")
            err.add_note(
                f"sub_agent_call: caller={caller_name} session={note_session} "
                f"last_attempted={attempt_label}"
            )
            err.add_note(
                f"sub_agent_call: content_len={len(content)} "
                f"instruction_len={len(instruction)} "
                f"max_completion_tokens={max_completion_tokens}"
            )
            raise err from last_exc

        result = (response.text or "").strip()

        duration_ms = (time.perf_counter() - start) * 1000

        usage = response.usage
        input_tokens = usage.prompt_tokens if usage else None
        output_tokens = usage.completion_tokens if usage else None

        span.set_attribute("sub_agent.duration_ms", round(duration_ms))
        if input_tokens is not None:
            span.set_attribute("sub_agent.input_tokens", input_tokens)
        if output_tokens is not None:
            span.set_attribute("sub_agent.output_tokens", output_tokens)
        span.set_attribute("sub_agent.result_length", len(result))
        span.set_attribute("sub_agent.is_fallback", is_fallback)

    # Log to sessions.db — prefer explicit session_id, fall back to tracing context
    resolved_session_id = session_id or tracing._session_id

    if resolved_session_id:
        session_store.append_llm_event(
            session_id=resolved_session_id,
            model_label=model_label,
            is_fallback=is_fallback,
            ttft_ms=None,
            total_ms=duration_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    # Add as observation on the current turn trace in Langfuse.
    tracing.add_sub_agent_observation(
        name=f"sub_agent:{caller_name}",
        instruction=instruction,
        content=content,
        output=result,
        model=model_label,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
    )

    logger.info(
        "sub_agent_call: done — %d chars in, %d chars out, "
        "input_tokens=%s, output_tokens=%s, %.0fms",
        len(content),
        len(result),
        input_tokens,
        output_tokens,
        duration_ms,
    )
    return SubAgentResult(
        text=result,
        model=model_label,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
    )
