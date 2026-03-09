# src/agent/memory.py
# Session memory: context loading and post-session summary generation.

import logging

from textwrap import dedent

from knowledge import session_store, vector_store
from livekit.agents import llm
from livekit.plugins import openai

logger = logging.getLogger(__name__)


def build_memory_context() -> str:
    """Build dynamic context from last session summary and user preferences."""
    parts: list[str] = []

    summary = session_store.get_last_session_summary()
    if summary:
        logger.info("Loaded previous session summary: %s", summary[:100])
        parts.append(f"Last session summary: {summary}")

    prefs = session_store.get_all_preferences()
    if prefs:
        logger.info("Loaded %d user preference(s)", len(prefs))
        pref_lines = [f"  - {k}: {v}" for k, v in prefs.items()]
        parts.append("User preferences:\n" + "\n".join(pref_lines))

    if not parts:
        logger.info("No memory context found (first session)")

    return "\n".join(parts)


async def generate_session_summary(
    session_id: str, model: str = "gpt-4.1-mini"
) -> None:
    """Generate a summary of the session transcript and persist it.

    Runs after disconnect — fire-and-forget, non-blocking.
    """
    try:
        turns = session_store.get_session_turns(session_id)
        logger.info(
            "Generating summary for session %s (%d turns)", session_id, len(turns)
        )
        if not turns:
            session_store.end_session(session_id)
            return

        transcript = "\n".join(f"{t.role}: {t.content}" for t in turns)

        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(
            role="system",
            content=dedent(
                """
                Summarise this voice conversation between AI Newsletter Assisten
                and User. Focus on what newsletter and content were discussed
                during the session. And include any action taken or deciion made.
                Keep the summaries in 3 to 5 sentences, use more only when more
                contents were discussed
            """
            ),
        )
        chat_ctx.add_message(role="user", content=transcript[:8000])

        llm_instance = openai.LLM(model=model)
        response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
        summary = response.text

        session_store.end_session(session_id, summary.strip() or None)

        # Index the conversation transcript into ChromaDB
        vector_store.upsert_session(
            session_id=session_id,
            turns_text=transcript,
            metadata={"started_at": turns[0].timestamp.isoformat()},
        )
        logger.info("Session %s summarized and indexed", session_id)
    except Exception:
        logger.exception("Failed to summarize session %s", session_id)
        session_store.end_session(session_id)
