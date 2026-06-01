# src/agent/memory/summarize.py
# Standalone script for generating a session summary outside the LiveKit process.
#
# Usage: python -m agent.memory.summarize <session_id>

import asyncio
import logging
import sys

from datetime import date

from core import llm as core_llm
from core.llm import call as llm_call
from core.notes import NOTES_DIR
from core.prompts import get_prompt
from knowledge import session_store, vector_store

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

_SUMMARY_PROMPT = get_prompt("session_summary", "current")


def _register_sinks() -> None:
    """Register telemetry sinks for the subprocess context.

    `tracing.init()` only runs inside the LiveKit agent worker — this
    subprocess has no Langfuse client and no OTel provider, but `core.llm`
    still flows through `_emit_telemetry`, and the DB-side sinks (`llm_events`,
    `sub_agent_calls`) are useful regardless of the Langfuse side.

    Without this wiring, the `summarize` call lands in neither table —
    silently dropping the only post-session sub-agent invocation.
    """
    core_llm.register_llm_event_sink(session_store.append_llm_event)
    core_llm.register_sub_agent_call_sink(session_store.append_sub_agent_call)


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

    # Higher temperature for natural variation in summaries.
    # 500 tokens sufficient for 80-150 word summaries.
    result = await llm_call(
        content=transcript,
        instruction=_SUMMARY_PROMPT,
        caller_name="summarize",
        temperature=0.7,
        max_completion_tokens=500,
        session_id=session_id,
    )
    session_store.end_session(session_id, result.text or None)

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
    _register_sinks()
    try:
        asyncio.run(summarize(session_id))
    except Exception:
        logger.exception("Failed to summarize session %s", session_id)
        session_store.end_session(session_id)
        sys.exit(1)


if __name__ == "__main__":
    main()
