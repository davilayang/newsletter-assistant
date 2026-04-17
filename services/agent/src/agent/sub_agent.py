# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Used by rich extraction (Phase B) and future context compression.
# Pattern borrowed from summarize.py — creates a fresh ChatContext per call.

import logging
import time

from pathlib import Path

from livekit.agents import llm

from .model_factory import build_sub_agent_llm

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts"

EXTRACTION_PROMPT = (_PROMPTS_DIR / "extraction.txt").read_text()


async def sub_agent_call(content: str, instruction: str) -> str:
    """Make a standalone LLM call to process content outside the main ChatContext.

    Creates a fresh ChatContext with the instruction as system message and
    content as user message, then calls build_sub_agent_llm() to process it.
    The result never enters the main agent's context.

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

    llm_instance = build_sub_agent_llm(temperature=0.3, max_completion_tokens=1500)
    response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
    result = (response.text or "").strip()

    duration_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "sub_agent_call: done — %d chars in, %d chars out, %.0fms",
        len(content),
        len(result),
        duration_ms,
    )
    return result
