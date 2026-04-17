# src/agent/summarize.py
# Standalone script for generating a session summary outside the LiveKit process.
#
# Usage: python -m agent.summarize <session_id>

import asyncio
import logging
import sys

from datetime import date
from pathlib import Path

from core.notes import NOTES_DIR
from knowledge import session_store, vector_store
from livekit.agents import llm

from .model_factory import build_sub_agent_llm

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

    _prompts_dir = Path(__file__).parent / "prompts"
    _summary_prompt = (_prompts_dir / "session_summary.txt").read_text()

    chat_ctx = llm.ChatContext()
    chat_ctx.add_message(role="system", content=_summary_prompt)
    chat_ctx.add_message(role="user", content=transcript)

    # Higher temperature for natural variation in summaries.
    # 500 tokens sufficient for 80-150 word summaries.
    llm_instance = build_sub_agent_llm(temperature=0.7, max_completion_tokens=500)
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
