# src/agent/sub_agent.py
# Standalone LLM calls for content processing outside the main ChatContext.
#
# Used by rich extraction (Phase B) and future context compression.
# Pattern borrowed from summarize.py — creates a fresh ChatContext per call.

import logging

from livekit.agents import llm

from .model_factory import build_summary_llm

logger = logging.getLogger(__name__)

# Extraction prompt for article content — produces a structured summary
# that preserves key information for discussion without raw content bloat.
EXTRACTION_PROMPT = """\
Extract the key information from this article/content for a voice conversation.

Produce a structured extraction with these sections:
- **Key Arguments & Claims**: The main points the author makes (3-5 bullet points)
- **Important Quotes**: Notable verbatim quotes worth discussing (2-3 max)
- **Data & Examples**: Specific numbers, statistics, case studies, or examples mentioned
- **Author's Conclusion**: What the author concludes or recommends

Rules:
- Be thorough but concise — aim for 2000-3000 characters total.
- Preserve factual accuracy — do not infer or add information not in the source.
- Use plain text, no markdown formatting (this will be spoken aloud).
- If the content is a transcript (podcast/YouTube), focus on the speaker's key insights.
- If the content is too short for all sections, skip empty ones."""


async def sub_agent_call(content: str, instruction: str) -> str:
    """Make a standalone LLM call to process content outside the main ChatContext.

    Creates a fresh ChatContext with the instruction as system message and
    content as user message, then calls build_summary_llm() to process it.
    The result never enters the main agent's context.

    Args:
        content: The text to process (article, transcript, etc.).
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
