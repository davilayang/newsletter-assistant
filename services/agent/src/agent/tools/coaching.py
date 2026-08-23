# tools/coaching.py
# start_apply_coaching — the single door into the apply-coaching AgentTask.
# The docstring is the D1c variant from the 2026-07-08 fire-rate matrix
# (12–13/13 on explicit apply-verb sentences with the paired main-prompt
# line, FP 0/40); its trigger verbs and the one blunt negative are
# load-bearing — don't reword casually.

import json
import logging
import time

from knowledge import session_store
from livekit.agents import RunContext, function_tool

from ..articulation import (
    COACH_AGENT_NAME,
    ArticulationCoachTask,
    build_coach_instructions,
    clear_coach_active,
    is_coach_active,
    load_profile_card,
    load_topic_card,
    mark_coach_active,
    normalize_outcome,
)
from ._common import get_active_content_id

logger = logging.getLogger(__name__)

# Suppress an immediate re-fire on the turn right after handback: the main
# agent should continue from the returned articulation, not re-enter.
_LAST_HANDBACK_AT: dict[str, float] = {}
_REFIRE_COOLDOWN_S = 10.0

_THREAD_TAIL_ITEMS = 4

_HANDOFF_ACK = "Okay — let's get the coach to help you develop this."


def _thread_tail(context: RunContext) -> list[str]:
    try:
        items = context.session.current_agent.chat_ctx.items
        tail = []
        for item in reversed(items):
            role = getattr(item, "role", None)
            text = getattr(item, "text_content", None)
            if role in ("user", "assistant") and text:
                tail.append(f"{role}: {text}")
            if len(tail) >= _THREAD_TAIL_ITEMS:
                break
        return list(reversed(tail))
    except Exception:
        logger.warning("coach thread-tail extraction failed", exc_info=True)
        return []


@function_tool()
async def start_apply_coaching(context: RunContext, user_ask: str) -> str:
    """Use this when the user points at their OWN work — a project, a
    codebase, a decision they face — and wants the content applied to it, or
    asks to be guided through doing that ("help me apply this to X", "walk me
    through using this"). Do not answer those yourself; hand off to the coach.
    The coach takes over the conversation for a few turns and returns the
    user's target and mapping; continue from that.

    Do NOT use it for a question ABOUT the content, even when the question is
    forward-looking: "what would you do next?", "what does the author
    recommend?", "what's a sensible next step?" all ask for your answer in
    words, not a handoff. This tool seizes the conversation for several turns,
    so firing it on a question the user wanted answered is expensive to undo —
    when both readings are live, ask which they meant rather than guessing.

    Args:
        user_ask: The user's apply request, verbatim.
    """
    from .. import tracing

    # ponytail: process-global session id (same pattern as every other tool);
    # cooldown map + handback append resolve against the wrong session if one
    # worker process ever hosts two concurrent jobs. Single-user today.
    session_id = tracing._session_id
    # ponytail: near-unreachable while parallel_tool_calls=False on the
    # primary LLM; kept because a double-await wedges the session (SDK TODO:
    # "add a global lock for inline tasks") and the fallback LLM's respect
    # for the param is unverified. Delete when upstream lands that lock.
    if is_coach_active(session_id):
        return (
            "Apply coaching is already in progress — continue the current "
            "coaching conversation instead of restarting it."
        )
    if session_id and time.monotonic() - _LAST_HANDBACK_AT.get(session_id, 0.0) < (
        _REFIRE_COOLDOWN_S
    ):
        return (
            "Coaching just finished. Continue from the user's articulation "
            "in the previous tool result; do not restart coaching."
        )
    content_id = get_active_content_id(session_id)
    if content_id is None:
        return (
            "No content is open yet. Ask the user to fetch an article or "
            "episode first, then start apply coaching."
        )

    profile: dict = {}
    topic: dict = {}
    try:
        profile = load_profile_card()
    except Exception:
        logger.warning("coach profile card load failed", exc_info=True)
    try:
        topic = load_topic_card(content_id)
    except Exception:
        logger.warning("coach topic card load failed", exc_info=True)

    instructions = build_coach_instructions(
        user_ask=user_ask,
        profile=profile,
        topic=topic,
        thread_tail=_thread_tail(context),
    )

    from livekit.agents import NOT_GIVEN, NotGivenOr
    from livekit.agents import tts as lk_tts

    from ..model_factory import build_coach_tts

    # Coach voice is cosmetic — never let it block coaching. Fall back to
    # inheriting the session TTS on any build failure.
    coach_tts: NotGivenOr[lk_tts.TTS | None] = NOT_GIVEN
    try:
        coach_tts = build_coach_tts()
    except Exception:
        logger.warning(
            "coach TTS build failed — inheriting session voice", exc_info=True
        )

    logger.info("start_apply_coaching: handing off (content_id=%s)", content_id)
    # Flag BEFORE the spoken marker (codex re-review): the say() is
    # interruptible and the activity swap only happens at the task await —
    # a barge-in during the ack must already attribute to the coach.
    mark_coach_active(session_id)
    try:
        # Deterministic spoken marker in the MAIN voice before the coach's
        # voice takes over — the LLM can't be trusted to announce it.
        try:
            await context.session.say(_HANDOFF_ACK)
        except Exception:
            logger.warning("handoff announcement failed", exc_info=True)
        raw = await ArticulationCoachTask(instructions, tts=coach_tts)
        outcome = normalize_outcome(raw, fallback_status="done")
    except Exception as exc:
        # Session close / interruption cancels the task (spike: ToolError
        # "cancelled"). Hand back an interrupted outcome so the main agent
        # acknowledges instead of erroring or essaying.
        logger.info("coach ended abnormally (%s: %s)", type(exc).__name__, exc)
        outcome = normalize_outcome(None)
    finally:
        clear_coach_active(session_id)
        if session_id:
            _LAST_HANDBACK_AT[session_id] = time.monotonic()

    if session_id:
        try:
            session_store.append_event(
                session_id,
                type="coach_handback",
                content=json.dumps(outcome),
                agent=COACH_AGENT_NAME,
            )
        except Exception:
            logger.warning("coach_handback event write failed", exc_info=True)

    logger.info("start_apply_coaching: handback %s", outcome)
    return json.dumps(outcome)
