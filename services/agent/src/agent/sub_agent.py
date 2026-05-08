# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Owns: sub_agent_call (raw LLM call).
# LLM events are logged to sessions.db alongside the main agent's metrics.

import logging
import time

from dataclasses import dataclass

from knowledge import session_store
from livekit.agents import llm
from opentelemetry import trace as otel_trace

from . import tracing
from .model_factory import build_sub_agent_llm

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
) -> SubAgentResult:
    """Make a standalone LLM call to process content outside the main ChatContext.

    Creates a fresh ChatContext with the instruction as system message and
    content as user message, then calls build_sub_agent_llm() to process it.
    The result never enters the main agent's context.

    LLM usage is logged to the llm_events table (sessions.db) with a
    "sub_agent/" prefix on the model label.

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

        llm_instance = build_sub_agent_llm(
            temperature=temperature, max_completion_tokens=max_completion_tokens
        )

        # FIXME: FallbackAdapter.label returns the adapter class name, not the
        # actual model that handled the request. Need LiveKit SDK to expose this.
        model_label = f"sub_agent/{getattr(llm_instance, '_label', 'unknown')}"
        span.set_attribute("sub_agent.model", model_label)

        try:
            response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
        except Exception as exc:
            # Attach call-site context so the original exception type and
            # traceback are preserved while logs/Langfuse capture *which*
            # caller, session, and model produced the failure.
            note_session = session_id or tracing._session_id or "unknown"
            exc.add_note(
                f"sub_agent_call: caller={caller_name} session={note_session} "
                f"model={model_label}"
            )
            exc.add_note(
                f"sub_agent_call: content_len={len(content)} "
                f"instruction_len={len(instruction)} "
                f"max_completion_tokens={max_completion_tokens}"
            )
            raise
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

    # Log to sessions.db — prefer explicit session_id, fall back to tracing context
    resolved_session_id = session_id or tracing._session_id

    if resolved_session_id:
        session_store.append_llm_event(
            session_id=resolved_session_id,
            model_label=model_label,
            is_fallback=False,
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
