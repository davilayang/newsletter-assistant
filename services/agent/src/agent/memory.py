# src/agent/memory.py
# Session memory: context loading and post-session summary generation.

import logging

from datetime import datetime, timezone

from knowledge import session_store
from livekit.agents import ChatContext

logger = logging.getLogger(__name__)


def build_chat_context(*, system_as_user: bool = False) -> ChatContext:
    """Build a pre-populated ChatContext with memory from prior sessions.

    Adds separate messages for today's date, user preferences, and recent
    session summaries so the LLM sees structured context rather than a
    single concatenated string.

    Args:
        system_as_user: If True, inject system-role messages as "user" instead.
            Workaround for models (e.g. Qwen via Ollama) whose chat template
            drops mid-conversation system messages.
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
            role="user" if system_as_user else "system",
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


def end_session_and_summarize(session_id: str) -> None:
    """Mark session as ended and spawn a detached subprocess to generate the summary.

    The subprocess runs outside the LiveKit process lifecycle, so it won't be
    killed when the agent shuts down. Safe to call multiple times — only the
    first call spawns the subprocess.
    """
    import subprocess
    import sys

    existing = session_store.get_session(session_id)
    if existing and existing.ended_at is not None:
        logger.info("Session %s already ended, skipping", session_id)
        return

    session_store.end_session(session_id)
    logger.info("Session %s ended", session_id)

    # Run session evaluators and post scores to Langfuse
    try:
        from agent.evaluators.run import evaluate_session, post_scores_to_langfuse

        scores = evaluate_session(session_id)
        if scores:
            post_scores_to_langfuse(session_id, scores)
    except Exception:
        logger.warning("Session evaluation failed for %s", session_id, exc_info=True)

    # Spawn summary generation subprocess
    logger.info("Spawning summary subprocess for session %s", session_id)
    subprocess.Popen(
        [sys.executable, "-m", "agent.summarize", session_id],
        start_new_session=True,
    )
