# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Used by context compression and (future) rich article extraction.
# Pattern borrowed from summarize.py — creates a fresh ChatContext per call.

import logging

from livekit.agents import llm

from .model_factory import build_summary_llm

logger = logging.getLogger(__name__)


async def sub_agent_call(content: str, instruction: str) -> str:
    """Make a standalone LLM call to process content outside the main ChatContext.

    Creates a fresh ChatContext with the instruction as system message and
    content as user message, then calls build_summary_llm() to process it.
    The result never enters the main agent's context.

    Args:
        content: The text to process (conversation transcript, article, etc.).
        instruction: System prompt for the sub-agent LLM.

    Returns:
        The LLM response text, stripped of whitespace.
    """
    chat_ctx = llm.ChatContext()
    chat_ctx.add_message(role="system", content=instruction)
    chat_ctx.add_message(role="user", content=content)

    llm_instance = build_summary_llm()
    response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
    return response.text.strip()
