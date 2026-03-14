# src/agent/memory.py
# Session memory: context loading and post-session summary generation.

import logging

from datetime import datetime, timezone
from textwrap import dedent

from knowledge import session_store, vector_store
from livekit.agents import ChatContext, llm
from livekit.plugins import openai

logger = logging.getLogger(__name__)


def build_chat_context() -> ChatContext:
    """Build a pre-populated ChatContext with memory from prior sessions.

    Adds separate messages for today's date, user preferences, and recent
    session summaries so the LLM sees structured context rather than a
    single concatenated string.
    """
    chat_ctx = ChatContext()

    # 1. Current date and time
    now = datetime.now(tz=timezone.utc)
    timestamp = now.strftime("%A, %B %d, %Y at %I:%M %p UTC")
    chat_ctx.add_message(
        role="assistant",
        content=f"Current date and time: {timestamp}.",
    )
    logger.info("Injected timestamp: %s", timestamp)

    # 2. User preferences (v2 natural-language instructions)
    prefs = session_store.list_preferences()
    if prefs:
        pref_lines = [f"- {p.instruction}" for p in prefs]
        chat_ctx.add_message(
            role="system",
            content="User preferences (apply these throughout the session):\n"
            + "\n".join(pref_lines),
        )
        logger.info("Injected %d user preference(s)", len(prefs))

    # 3. Recent session summaries (up to 3)
    recent = session_store.get_recent_sessions(limit=3)
    summaries = [s for s in recent if s.summary]
    if summaries:
        lines: list[str] = []
        for s in summaries:
            date_str = s.started_at.strftime("%Y-%m-%d %H:%M")
            lines.append(f"[{date_str}] {s.summary}")
        chat_ctx.add_message(
            role="assistant",
            content="Previous conversation session summaries:\n" + "\n".join(lines),
        )
        logger.info("Injected %d recent session summary(ies)", len(summaries))

    if not prefs and not summaries:
        logger.info("No memory context found (first session)")

    return chat_ctx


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
                Summarise this voice conversation between the
                AI Newsletter Assistant and the user. Focus on
                which newsletters and articles were discussed.
                Include any actions taken or decisions made.
                Write 3 to 5 sentences; use more only for
                content-dense sessions.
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
