# src/agent/memory/context.py
# Session memory: context loading, per-turn Topic/Profile injection,
# and post-session summary lifecycle.
#
# ── Prompt-caching contract ──────────────────────────────────────────────────
# OpenAI auto-caches any prefix ≥1024 tokens that is sent token-for-token
# identical across calls (50% discount on cached input tokens). Anthropic
# offers explicit `cache_control` breakpoints (90% discount); not used here
# but worth revisiting if/when the primary LLM swaps to Claude.
#
# This module preserves the auto-cache by following two rules:
#
#   1. `build_chat_context` is called ONCE per session (in agent.py session
#      handler), NOT per-turn. The timestamp it inserts is set once and never
#      mutates for the rest of the session.
#
#   2. `inject_per_turn` only APPENDS messages to ChatContext — it never
#      modifies existing messages. Each turn's prefix is a strict superset
#      of the previous turn's, so the cached prefix from turn N-1 is reused
#      when serving turn N.
#
# Within a session, the LLM's prefix grows monotonically:
#   [system prompt]   ← static, caches across all sessions in window
#   [timestamp]       ← session-static, caches across all turns
#   [turn pairs ...]  ← appended only, caches incrementally as session grows
#   [topic card]      ← per-turn (only when settings.inject_topic_card); appended, never mutated
#   [profile card]    ← per-turn (only when settings.inject_profile_card); appended, never mutated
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

from dataclasses import dataclass
from datetime import datetime, timezone

from core.config import settings
from core.prompts.assembly import (
    build_session_prefix,
    compose_per_turn_messages,
)
from core.prompts.composers import (
    compose_profile_card_message,
    compose_topic_card_message,
)
from knowledge import session_store, user_store
from knowledge import store as corpus
from livekit.agents import ChatContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InjectResult:
    """What inject_per_turn did this turn — used by the caller for tracing.

    Fields surfaced so the agent caller can mirror them into Langfuse
    turn-trace metadata via the buffer_topic_card / buffer_profile_card
    helpers. Kept on InjectResult (vs re-fetching) because inject_per_turn
    already loaded both cards; the caller should not pay the cost twice.
    """

    topic_content_id: str | None = None
    topic_attrs_count: int = 0
    profile_attrs_count: int = 0
    profile_source: str = "card"  # "card" (canonical) or "none" (empty)
    # Composed system message text for each card — empty string when the
    # card wasn't injected. Mirrored into the per-turn trace's chat-array
    # input so the operator sees what shaped the response.
    topic_card_message: str = ""
    profile_card_message: str = ""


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
        # LLM judge (Sonnet-5) runs on a daemon thread, off this sync path.
        spawn_answer_verification(session_id)
    except Exception:
        logger.warning("Session evaluation failed for %s", session_id, exc_info=True)

    # Spawn summary generation subprocess
    logger.info("Spawning summary subprocess for session %s", session_id)
    subprocess.Popen(
        [sys.executable, "-m", "agent.memory.summarize", session_id],
        start_new_session=True,
    )


def inject_per_turn(
    chat_ctx: ChatContext,
    user_text: str,
    *,
    session_id: str,
    turn_index: int,
    content_id: str | None = None,
) -> InjectResult:
    """Append Topic Card + Profile Card system messages for this turn.

    Both cards are flag-gated and default off: the Topic Card on
    `settings.inject_topic_card`, the Profile Card on
    `settings.inject_profile_card`. When a flag is off the corresponding
    card is loaded as `{}`, so no system message is appended and the
    InjectResult reports it absent. Both default off because a system-role
    card structurally out-ranks the tool-role source (authority inversion);
    flip either flag on only to A/B the historical always-on behaviour.

    Side effects:
      - APPENDS system messages to chat_ctx (Topic Card then Profile Card,
        either dropped when empty/flag-off). Strict append — never mutates
        existing messages, preserving the prompt-cache contract documented
        at the top of this module.

    Returns an InjectResult so the caller can mirror the same data into
    Langfuse tracing without re-deriving it.
    """
    db_path = user_store.DB_PATH
    profile_card = (
        user_store.get_profile_card(db_path=db_path)
        if settings.inject_profile_card
        else {}
    )
    topic_card: dict[str, str | list[str]] = (
        corpus.get_topic_card(content_id, db_path=corpus.DB_PATH)
        if content_id and settings.inject_topic_card
        else {}
    )

    messages = compose_per_turn_messages(
        topic_card=topic_card,
        profile_card=profile_card,
    )
    for m in messages:
        chat_ctx.add_message(role="system", content=m["content"])

    topic_card_message = compose_topic_card_message(topic_card) if topic_card else ""
    profile_card_message = (
        compose_profile_card_message(profile_card) if profile_card else ""
    )

    logger.info(
        "inject_per_turn: topic_attrs=%d profile_attrs=%d",
        len(topic_card),
        len(profile_card),
    )
    return InjectResult(
        topic_content_id=content_id if topic_card else None,
        topic_attrs_count=len(topic_card),
        profile_attrs_count=len(profile_card),
        profile_source="card" if profile_card else "none",
        topic_card_message=topic_card_message,
        profile_card_message=profile_card_message,
    )


def resume_greeting(title: str, author: str | None, hour: int) -> str:
    """Templated session-start offer to pick the previous session's piece back up."""
    part = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
    byline = f" by {author}" if author else ""
    return f"Good {part}. Last time was {title}{byline}, want to pick that back up?"
