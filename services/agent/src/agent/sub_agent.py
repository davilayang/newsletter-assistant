# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Owns: sub_agent_call (raw LLM call), extract_content (extraction workflow).
# LLM events are logged to sessions.db alongside the main agent's metrics.

import logging
import time

from dataclasses import dataclass
from pathlib import Path

from knowledge import session_store
from livekit.agents import llm
from opentelemetry import trace as otel_trace

from . import tracing
from .model_factory import build_sub_agent_llm

# Re-declare here to avoid importing from tools._common (which triggers
# the full tools import chain including Gmail auth at import time).
MIN_EXTRACTION_CHARS = 4_000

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


def _wrap_untrusted(content: str) -> str:
    return f"<untrusted_content>\n{content}\n</untrusted_content>"


logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts"

EXTRACTION_PROMPT = (_PROMPTS_DIR / "extraction.txt").read_text()


async def sub_agent_call(
    content: str,
    instruction: str,
    *,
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

        response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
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
    # Derive name from the calling function (e.g. "sub_agent:extract_content").
    import inspect

    caller_name = inspect.stack()[1].function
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


async def extract_content(content: str, content_id: str, caller: str) -> str:
    """Run extraction sub-agent on content, falling back to raw on error.

    Short content (< MIN_EXTRACTION_CHARS) skips extraction entirely.
    Results are wrapped in <extraction> tags or <untrusted_content> tags
    (fallback), with [content_id: ...] prepended.

    Args:
        content: Raw fetched article/transcript text.
        content_id: Opaque ID from store.make_content_id.
        caller: Logger label (e.g. "fetch_listing_article").
    """
    prefix = f"[content_id: {content_id}]"

    if len(content) < MIN_EXTRACTION_CHARS:
        logger.info(
            "%s: short content (%d chars), skipping extraction", caller, len(content)
        )
        return f"{prefix}\n\n{_wrap_untrusted(content)}"

    try:
        result = await sub_agent_call(content=content, instruction=EXTRACTION_PROMPT)
        logger.info(
            "%s: extracted %d chars from %d chars",
            caller,
            len(result.text),
            len(content),
        )
        return (
            f"{prefix}\n\n<extraction>\n{result.text}\n</extraction>"
            f"\n{result.metrics_suffix()}"
        )
    except Exception:
        logger.warning(
            "%s: extraction failed, falling back to raw content",
            caller,
            exc_info=True,
        )
        return f"{prefix}\n\n{_wrap_untrusted(content)}"
