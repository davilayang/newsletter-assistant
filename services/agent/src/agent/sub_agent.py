# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Used by rich extraction (Phase B) and future context compression.
# Pattern borrowed from summarize.py — creates a fresh ChatContext per call.
# LLM events are logged to sessions.db alongside the main agent's metrics.

import logging
import time

from pathlib import Path

from knowledge import session_store
from livekit.agents import llm

from . import tracing
from .model_factory import build_sub_agent_llm

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts"

EXTRACTION_PROMPT = (_PROMPTS_DIR / "extraction.txt").read_text()


async def sub_agent_call(content: str, instruction: str) -> str:
    """Make a standalone LLM call to process content outside the main ChatContext.

    Creates a fresh ChatContext with the instruction as system message and
    content as user message, then calls build_sub_agent_llm() to process it.
    The result never enters the main agent's context.

    LLM usage is logged to the llm_events table (sessions.db) with a
    "sub_agent/" prefix on the model label.

    Args:
        content: The text to process (article, transcript, etc.).
        instruction: System prompt for the sub-agent LLM.

    Returns:
        The LLM response text, stripped of whitespace.
    """
    logger.info(
        "sub_agent_call: starting — %d chars content, %d chars instruction",
        len(content),
        len(instruction),
    )
    start = time.perf_counter()

    chat_ctx = llm.ChatContext()
    chat_ctx.add_message(role="system", content=instruction)
    chat_ctx.add_message(role="user", content=content)

    # Low temperature for factual accuracy (quotes, data points).
    # 1500 tokens = 2x headroom for 2000-3000 char extractions (~750 tokens).
    llm_instance = build_sub_agent_llm(temperature=0.3, max_completion_tokens=1500)
    response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
    result = (response.text or "").strip()

    duration_ms = (time.perf_counter() - start) * 1000

    # Log to sessions.db if we have a session context
    session_id = tracing._session_id
    usage = response.usage
    input_tokens = usage.prompt_tokens if usage else None
    output_tokens = usage.completion_tokens if usage else None
    model_label = f"sub_agent/{getattr(llm_instance, '_label', 'unknown')}"

    if session_id:
        session_store.append_llm_event(
            session_id=session_id,
            model_label=model_label,
            is_fallback=False,
            ttft_ms=None,
            total_ms=duration_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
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
    return result
