# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Owns: sub_agent_call (raw LLM call).
# LLM events are logged to sessions.db alongside the main agent's metrics.

import asyncio
import logging
import time

from dataclasses import dataclass

from knowledge import session_store
from livekit.agents import llm
from opentelemetry import trace as otel_trace

from . import tracing
from .model_factory import build_sub_agent_chain

_tracer = otel_trace.get_tracer("newsletter-agent")

# Per-backend timeout for sub-agent calls. Extractions on long content
# (YouTube transcripts, full arxiv papers) routinely run 30+ seconds on
# the primary backend, so this is intentionally generous — we want a
# timeout that catches a hung backend, not slow-but-progressing ones.
_SUB_AGENT_ATTEMPT_TIMEOUT_S = 60.0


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

        # Bypass LiveKit's FallbackAdapter for the sub-agent path so telemetry
        # records the actual backend that answered (not the wrapper class
        # name). Iterate the chain manually: try each LLM in order, fall
        # through on timeout or exception, label with the winner.
        chain = build_sub_agent_chain(
            temperature=temperature, max_completion_tokens=max_completion_tokens
        )

        response = None
        model_label = "sub_agent/unknown"
        is_fallback = False
        last_exc: BaseException | None = None
        attempt_label = "sub_agent/unknown"

        for idx, llm_instance in enumerate(chain):
            attempt_label = f"sub_agent/{getattr(llm_instance, '_label', 'unknown')}"
            try:
                response = await asyncio.wait_for(
                    llm_instance.chat(chat_ctx=chat_ctx).collect(),
                    timeout=_SUB_AGENT_ATTEMPT_TIMEOUT_S,
                )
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
                    _SUB_AGENT_ATTEMPT_TIMEOUT_S,
                )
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
            # Every backend in the chain failed — surface the last exception
            # with caller context attached so the original type/traceback
            # propagate and Langfuse/logs can attribute the failure.
            assert (
                last_exc is not None
            )  # chain is non-empty (validated in build_sub_agent_chain)
            note_session = session_id or tracing._session_id or "unknown"
            last_exc.add_note(
                f"sub_agent_call: caller={caller_name} session={note_session} "
                f"model={attempt_label} (last attempted; all backends failed)"
            )
            last_exc.add_note(
                f"sub_agent_call: content_len={len(content)} "
                f"instruction_len={len(instruction)} "
                f"max_completion_tokens={max_completion_tokens}"
            )
            raise last_exc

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
