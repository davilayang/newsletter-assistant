# src/agent/memory/context.py
# Session memory: context loading, lens injection, and post-session summary lifecycle.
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
#      handler), NOT per-turn. The summaries + timestamp it inserts are set
#      once and never mutate for the rest of the session.
#
#   2. `inject_per_turn` only APPENDS messages to ChatContext — it never
#      modifies existing messages. Each turn's prefix is a strict superset
#      of the previous turn's, so the cached prefix from turn N-1 is reused
#      when serving turn N.
#
# Within a session, the LLM's prefix grows monotonically:
#   [system prompt]  ← static, caches across all sessions in window
#   [summaries]      ← session-static, caches across all turns in this session
#   [timestamp]      ← session-static, caches across all turns
#   [turn pairs ...] ← appended only, caches incrementally as session grows
#   [lens system msg] ← per-turn, varies but never mutates after append
#   [user message]   ← new content for this turn
#
# Across sessions: summaries + timestamp differ, so cross-session cache hits
# are limited to the static system prompt + tool definitions (which is still
# the largest single block — ~500–800 tokens).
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

from core.prompts.assembly import (
    PriorSummary,
    build_session_prefix,
    compose_lens_path_messages,
)
from core.prompts.composers import (
    compose_profile_card_message,
    compose_topic_card_message,
)
from knowledge import session_store, user_store
from knowledge import store as raw_store
from knowledge.user_store import FactRow
from livekit.agents import ChatContext

from agent.memory.lenses import Lens, pick_lens

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InjectResult:
    """What inject_per_turn did this turn — used by the caller for tracing."""

    lens_name: str
    chosen_by: str
    facts_count: int  # number of facts actually included in the message
    composed_message: str  # exact text appended to ChatContext as system role
    # Fields surfaced so the agent caller can mirror them into Langfuse
    # turn-trace metadata via the buffer_topic_card / buffer_profile_card
    # helpers. Kept on InjectResult (vs re-fetching) because inject_per_turn
    # already loaded both cards; the caller should not pay the cost twice.
    topic_content_id: str | None = None
    topic_attrs_count: int = 0
    profile_attrs_count: int = 0
    profile_source: str = "card"  # "card" (canonical) or "raw_facts" (fallback)
    # Composed system message text for each card — empty string when the
    # card wasn't injected. Mirrored into the per-turn trace's chat-array
    # input so the operator sees what shaped the response.
    topic_card_message: str = ""
    profile_card_message: str = ""


def build_chat_context(*, system_as_user: bool = False) -> ChatContext:
    """Build a pre-populated ChatContext with memory from prior sessions.

    Called ONCE at session start (see `agent.py` session handler), not per
    turn. Adds two messages: recent session summaries followed by the
    current timestamp. Both are fixed for the rest of the session.

    Order matters for prompt caching — see the module-level cache contract.
    Summaries first (longer, more cache-relevant if reused across model
    cache windows); timestamp last (smaller, varies between sessions).

    Args:
        system_as_user: If True, inject system-role messages as "user" instead.
            Workaround for models (e.g. Qwen via Ollama) whose chat template
            drops mid-conversation system messages.
    """
    chat_ctx = ChatContext()
    recent = session_store.get_recent_sessions(limit=3)
    summaries = [
        PriorSummary(started_at=s.started_at, summary=s.summary)
        for s in recent
        if s.summary
    ]
    messages = build_session_prefix(summaries, datetime.now(tz=timezone.utc))

    for m in messages:
        if m["role"] == "assistant" and system_as_user:
            chat_ctx.add_message(role="user", content=m["content"])
        elif m["role"] == "assistant":
            chat_ctx.add_message(role="assistant", content=m["content"])
        else:
            chat_ctx.add_message(role="system", content=m["content"])

    if summaries:
        logger.info("Injected %d recent session summary(ies)", len(summaries))
    else:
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

    # Flush pending OTel spans so the trace exists in Langfuse before scores are posted
    try:
        from agent import tracing

        tracing.force_flush()
    except Exception:
        logger.debug("Span flush failed", exc_info=True)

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
        [sys.executable, "-m", "agent.memory.summarize", session_id],
        start_new_session=True,
    )


def compose_lens_message(lens: Lens, facts: list[FactRow]) -> str:
    """Compose the per-turn injection text: lens instruction + selected facts.

    If lens.suppresses_profile is True, only the instruction is included.
    The output is plain text — no headers naming the lens. Caller adds
    this to ChatContext as a system message.
    """
    parts = [lens.instruction]
    if not lens.suppresses_profile and facts:
        parts.append("Relevant about you:")
        for f in facts:
            parts.append(f"- {f.relation}: {f.object}")
    return "\n".join(parts)


def inject_per_turn(
    chat_ctx: ChatContext,
    user_text: str,
    *,
    session_id: str,
    turn_index: int,
    topic: str | None = None,
    content_id: str | None = None,
) -> InjectResult:
    """Pick a lens, inject lens-aware context, log the activation.

    Side effects:
      - APPENDS a system message to chat_ctx with the composed lens
        instruction + selected facts (or just instruction if the lens
        suppresses profile). Strict append — never mutates existing
        messages, preserving the prompt-cache contract documented at
        the top of this module.
      - Calls touch_fact for every injected fact
      - Calls append_lens_log

    Returns an InjectResult so the caller can mirror the same data into
    Langfuse tracing without re-deriving it (lens picking + fact selection
    is idempotent but not free).
    """
    db_path = user_store.DB_PATH
    # Phase 1 reads all currently-valid facts every turn. Acceptable at
    # ≤ ~100 facts (single-user manual entry); the SELECT is sub-millisecond
    # against the partial index. If the LLM judge in Phase 2 grows the
    # facts table past ~1000 rows, push lens.relation_filter into SQL via
    # list_facts(relations=lens.relation_filter) — but that requires
    # pick_lens to also accept a pre-filtered set, since override-trigger
    # detection ignores facts entirely.
    all_facts = user_store.list_facts(db_path=db_path)
    profile_card = user_store.get_profile_card(db_path=db_path)
    topic_card: dict[str, str | list[str]] = (
        raw_store.get_topic_card(content_id, db_path=raw_store.DB_PATH)
        if content_id
        else {}
    )
    lens, chosen_by = pick_lens(user_text, all_facts, topic)

    # Resolve lens message + side-effect state per the four branches:
    #   profile_card present, lens enabled  → lens message (no facts) + no touch_fact
    #   profile_card present, lens disabled → no lens message, source=card
    #   profile_card empty,   lens disabled → no lens message, source=none
    #   profile_card empty,   lens enabled  → raw-facts fallback (deprecated)
    composed = ""
    selected: list[FactRow] = []
    facts_in_message = 0
    if profile_card:
        if lens.name != "disabled":
            composed = compose_lens_message(lens, [])
        profile_source = "card"
    elif lens.name == "disabled":
        profile_source = "none"
    else:
        # DEPRECATED: raw-facts fallback. Removed once every active user has
        # at least one currently-valid `profile_attrs` row.
        selected = select_facts_for_lens(lens, all_facts)
        composed = compose_lens_message(lens, selected)
        facts_in_message = 0 if lens.suppresses_profile else len(selected)
        profile_source = "raw_facts"

    # Build the Topic → Profile → lens block via shared assembler. Empty
    # cards / empty lens drop out of the list. Strict-append preserves the
    # prompt-prefix cache contract documented at the top of this module.
    lens_message = composed if composed else None
    messages = compose_lens_path_messages(
        topic_card=topic_card,
        profile_card=profile_card,
        lens_message=lens_message,
    )
    for m in messages:
        chat_ctx.add_message(role="system", content=m["content"])

    if profile_source == "raw_facts" and not lens.suppresses_profile:
        for f in selected:
            user_store.touch_fact(f.id, db_path=db_path)

    topic_card_message = compose_topic_card_message(topic_card) if topic_card else ""
    profile_card_message = (
        compose_profile_card_message(profile_card) if profile_card else ""
    )

    session_store.append_lens_log(
        session_id,
        turn_index=turn_index,
        lens=lens.name,
        chosen_by=chosen_by,
        topic=topic,
        db_path=db_path,
    )
    logger.info(
        "inject_per_turn: lens=%s chosen_by=%s facts=%d",
        lens.name,
        chosen_by,
        facts_in_message,
    )
    return InjectResult(
        lens_name=lens.name,
        chosen_by=chosen_by,
        facts_count=facts_in_message,
        composed_message=composed,
        topic_content_id=content_id if topic_card else None,
        topic_attrs_count=len(topic_card),
        profile_attrs_count=len(profile_card),
        profile_source=profile_source,
        topic_card_message=topic_card_message,
        profile_card_message=profile_card_message,
    )


def select_facts_for_lens(
    lens: Lens,
    all_facts: list[FactRow],
    *,
    k: int = 6,
) -> list[FactRow]:
    """Filter facts by lens.relation_filter, sort by (weight DESC, last_used_at DESC), top k.

    Facts with last_used_at = None sort last (treated as most-stale).
    """
    filtered = [f for f in all_facts if f.relation in lens.relation_filter]

    def _sort_key(f: FactRow) -> tuple[float, float]:
        # Negate weight so DESC; use timestamp.timestamp() with -inf fallback
        last_used = f.last_used_at.timestamp() if f.last_used_at else float("-inf")
        return (-f.weight, -last_used)

    filtered.sort(key=_sort_key)
    return filtered[:k]
