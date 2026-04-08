# src/agent/summarize.py
# Standalone script for generating a session summary outside the LiveKit process.
#
# Usage: python -m agent.summarize <session_id>

import asyncio
import logging
import sys

from datetime import date
from textwrap import dedent

from core.notes import NOTES_DIR
from knowledge import session_store, vector_store
from livekit.agents import llm

from .model_factory import build_summary_llm

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def summarize(session_id: str) -> None:
    session = session_store.get_session(session_id)
    if session and session.summary is not None:
        logger.info("Session %s already has a summary, skipping", session_id)
        return

    turns = session_store.get_session_turns(session_id)
    if not turns:
        logger.info("Session %s has no turns, skipping", session_id)
        return

    logger.info("Generating summary for session %s (%d turns)", session_id, len(turns))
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
    summary = response.text.strip() or None

    session_store.end_session(session_id, summary)

    vector_store.upsert_session(
        session_id=session_id,
        turns_text=transcript,
        metadata={"started_at": turns[0].timestamp.isoformat()},
    )

    # Index today's notes file (if it exists) so notes become searchable via recall.
    today_str = str(date.today())
    notes_file = NOTES_DIR / f"{today_str}_notes.md"
    if notes_file.exists():
        notes_content = notes_file.read_text()
        if notes_content.strip():
            vector_store.upsert_notes(notes_date=today_str, notes_md=notes_content)
            logger.info("Indexed notes for %s", today_str)

    logger.info("Session %s summarized and indexed", session_id)


def main() -> None:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <session_id>", file=sys.stderr)
        sys.exit(1)

    session_id = sys.argv[1]
    try:
        asyncio.run(summarize(session_id))
    except Exception:
        logger.exception("Failed to summarize session %s", session_id)
        session_store.end_session(session_id)
        sys.exit(1)


if __name__ == "__main__":
    main()
