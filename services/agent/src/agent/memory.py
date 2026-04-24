# src/agent/memory.py
# Session memory: context loading and post-session summary generation.

import logging

from datetime import datetime, timezone

from knowledge import session_store
from livekit.agents import ChatContext

logger = logging.getLogger(__name__)


def build_chat_context(*, system_as_user: bool = False) -> ChatContext:
    """Build a pre-populated ChatContext with memory from prior sessions.

    Adds separate messages for recent session summaries and today's date.
    Summaries come first (stable across turns, cache-friendly prefix),
    timestamp last (changes every turn).

    Args:
        system_as_user: If True, inject system-role messages as "user" instead.
            Workaround for models (e.g. Qwen via Ollama) whose chat template
            drops mid-conversation system messages.
    """
    chat_ctx = ChatContext()

    # 1. Recent session summaries (up to 3) — stable prefix for cache hits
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

    # 2. Current date and time — last in prefix (changes every turn)
    now = datetime.now(tz=timezone.utc)
    timestamp = now.strftime("%A, %B %d, %Y at %I:%M %p UTC")
    chat_ctx.add_message(
        role="assistant",
        content=f"Current date and time: {timestamp}.",
    )
    logger.info("Injected timestamp: %s", timestamp)

    if not summaries:
        logger.info("No memory context found (first session)")

    return chat_ctx


def _update_trace_conversation(trace_id: str | None, session_id: str) -> None:
    """Populate Langfuse trace input with the full conversation.

    Without this, the Langfuse session view only shows the agent's initial
    greeting because the OTel trace has null input/output. This upserts the
    trace with conversation messages from sessions.db so the session view
    renders the complete chat thread.
    """
    if not trace_id:
        return

    from agent.tracing import get_langfuse_client

    client = get_langfuse_client()
    if not client:
        return

    turns = session_store.get_session_turns(session_id)
    if not turns:
        return

    messages = [{"role": t.role, "content": t.content} for t in turns]

    try:
        from langfuse.api.ingestion.types.ingestion_event import (
            IngestionEvent_TraceCreate,
        )
        from langfuse.api.ingestion.types.trace_body import TraceBody

        client.api.ingestion.batch(
            batch=[
                IngestionEvent_TraceCreate(
                    id=f"trace-io-{trace_id}",
                    timestamp=turns[0].timestamp.isoformat(),
                    body=TraceBody(id=trace_id, input=messages),
                )
            ]
        )
        logger.info(
            "Updated trace %s with %d conversation messages", trace_id, len(messages)
        )
    except Exception:
        logger.warning("Failed to update trace I/O for %s", trace_id, exc_info=True)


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

    # Flush pending OTel spans so the trace exists in Langfuse before scores are posted
    try:
        from agent import tracing

        tracing.force_flush()
    except Exception:
        logger.debug("Span flush failed", exc_info=True)

    # Populate trace I/O so the Langfuse session view shows the full conversation
    try:
        from agent import tracing

        _update_trace_conversation(tracing.get_trace_id(), session_id)
    except Exception:
        logger.debug("Trace I/O update failed", exc_info=True)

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
