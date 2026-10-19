# src/agent/memory/context.py
# Session memory: context loading and post-session summary lifecycle.
#
# ── Prompt-caching contract ──────────────────────────────────────────────────
# OpenAI auto-caches any prefix ≥1024 tokens that is sent token-for-token
# identical across calls (50% discount on cached input tokens). Anthropic
# offers explicit `cache_control` breakpoints (90% discount); not used here
# but worth revisiting if/when the primary LLM swaps to Claude.
#
# This module preserves the auto-cache: `build_chat_context` is called ONCE
# per session (in agent.py session handler), NOT per-turn. The timestamp it
# inserts is set once and never mutates for the rest of the session.
#
# Within a session, the LLM's prefix grows monotonically:
#   [system prompt]   ← static, caches across all sessions in window
#   [timestamp]       ← session-static, caches across all turns
#   [turn pairs ...]  ← appended only, caches incrementally as session grows
#   [user message]    ← new content for this turn
#
# Across sessions: the timestamp differs, so cross-session cache hits are
# limited to the static system prompt + tool definitions (which is still the
# largest single block — ~500–800 tokens).
#
# The sub-agent surface (`core.llm.call` / `call_structured`) follows the
# same auto-cache discipline via a separate three-message shape: a stable
# role preamble (`_SUB_AGENT_ROLE_PREAMBLE`), then content (cacheable when
# the same article body is reused — e.g. extract_content followed by
# ask_about_content drill-ins within a session), then the per-call
# instruction. See `packages/core/src/core/llm/call.py`.
# ─────────────────────────────────────────────────────────────────────────────

import logging

from datetime import datetime, timezone

from core.prompts.assembly import build_session_prefix
from knowledge import session_store
from livekit.agents import ChatContext

logger = logging.getLogger(__name__)


def build_chat_context(*, system_as_user: bool = False) -> ChatContext:
    """Build a pre-populated ChatContext with memory from prior sessions.

    Called ONCE at session start (see `agent.py` session handler), not per
    turn. Adds one message: the current timestamp, fixed for the rest of the
    session. (Prior-session summaries are no longer injected — see the
    Phase 0 note in the body.)

    Args:
        system_as_user: If True, inject system-role messages as "user" instead.
            Workaround for models (e.g. Qwen via Ollama) whose chat template
            drops mid-conversation system messages.
    """
    chat_ctx = ChatContext()
    # Phase 0 of the session-memory redesign: prior-session summaries are no
    # longer injected. Evidence (replay reference-rate audit + non-inferior
    # A/B) showed the recap prime added little next-session signal. Summary
    # generation/storage stay intact (frontend, MCP, replay still read them);
    # only this injection is removed. Pass an empty list so the prefix
    # degrades to timestamp-only.
    messages = build_session_prefix([], datetime.now(tz=timezone.utc))

    for m in messages:
        if m["role"] == "assistant" and system_as_user:
            chat_ctx.add_message(role="user", content=m["content"])
        elif m["role"] == "assistant":
            chat_ctx.add_message(role="assistant", content=m["content"])
        else:
            chat_ctx.add_message(role="system", content=m["content"])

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

    # Flush pending OTel spans so the trace exists in Langfuse before scores are posted
    try:
        from agent import tracing

        tracing.force_flush()
    except Exception:
        logger.debug("Span flush failed", exc_info=True)

    # Run session evaluators and post scores to Langfuse
    try:
        from agent.evaluators.run import (
            evaluate_session,
            post_scores_to_langfuse,
            spawn_answer_verification,
        )

        scores = evaluate_session(session_id)
        if scores:
            post_scores_to_langfuse(session_id, scores)
        # LLM judges (Sonnet-5) run in a detached process, off this sync path.
        spawn_answer_verification(session_id)
    except Exception:
        logger.warning("Session evaluation failed for %s", session_id, exc_info=True)

    # Spawn summary generation subprocess
    logger.info("Spawning summary subprocess for session %s", session_id)
    subprocess.Popen(
        [sys.executable, "-m", "agent.memory.summarize", session_id],
        start_new_session=True,
    )
