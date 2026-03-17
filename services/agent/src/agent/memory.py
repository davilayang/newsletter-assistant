# src/agent/memory.py
# Session memory: context loading and post-session summary generation.

import logging

from datetime import datetime, timezone
from textwrap import dedent

from knowledge import session_store, vector_store
from livekit.agents import ChatContext, llm

from .llm_factory import build_summary_llm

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


async def generate_session_summary(session_id: str) -> None:
    """Generate a summary of the session transcript and persist it.

    Runs after disconnect — fire-and-forget, non-blocking.
    """
    try:
        # Idempotent: skip if already summarized (e.g. idle timeout + shutdown both fire)
        existing = session_store.get_session(session_id)
        if existing and existing.ended_at is not None:
            logger.info("Session %s already ended, skipping summary", session_id)
            return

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
                """\
                Summarize a voice session for a newsletter reading assistant.

                Rules:
                - Focus on what the USER engaged with: articles chosen, questions
                  asked, opinions expressed, topics discussed. Skip assistant
                  greetings, article listings, and theme groupings — routine.
                - First sentence: lead with the content source(s) and 2-4 key
                  topics. This sentence appears truncated at 80 characters in the
                  UI; make it information-dense. Do NOT begin with "The user",
                  "The conversation", "During", or "This session".
                  Good: "Medium + The Batch — RAG chunking strategies, LFM 2.5 benchmarks."
                  Good: "User-provided Docker alternatives article — migration tradeoffs."
                  Bad:  "The user explored the Medium Daily Digest, focusing on..."
                - Do not use temporal self-references ("today", "this session",
                  "just now"). The summary is read in future sessions with a date
                  prefix attached.
                - Length: 5-8 sentences, 80-150 words. Trivial sessions (fewer than
                  3 substantive exchanges): one sentence only, no word-count target.
                - Refer to articles and topics by short labels (2-5 words).
                  Paraphrase long titles; use verbatim only if already short.
                - Omit routine actions (saving notes, indexing). Mention a save or
                  index only if the user explained why or stated a follow-up plan.
                - Plain text only. No bullets, markdown, or special characters.
                """
            ),
        )
        chat_ctx.add_message(role="user", content=transcript)

        llm_instance = build_summary_llm()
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
