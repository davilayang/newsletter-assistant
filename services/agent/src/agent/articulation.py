# src/agent/articulation.py
# Apply-coaching AgentTask — the multi-turn articulation loop at the
# transfer rung of the ladder (the USER articulates where the content
# applies to their own work; the coach probes, confirms, and corrects,
# never authoring the mapping). Entered via the `start_apply_coaching`
# tool, whose body awaits `ArticulationCoachTask`; the coach hands back a
# structured outcome through its own `finish_coaching` tool.
#
# The coach deliberately does NOT receive the full content — only the
# user's ask, the Profile card, the Topic card, and a short thread tail.
# Content-availability is controlled by construction, not instruction
# (prompt-only turn-back measured 0–2/30 when the essay-able content sat
# in context).

import logging

from core.config import settings
from core.prompts import get_prompt
from core.prompts.composers import (
    compose_profile_card_message,
    compose_topic_card_message,
)
from livekit.agents import NOT_GIVEN, AgentTask, NotGivenOr, RunContext, function_tool
from livekit.agents import tts as lk_tts

logger = logging.getLogger(__name__)

COACH_AGENT_NAME = "coach"

VALID_STATUSES = ("done", "deflected", "interrupted")

# Module-level per-session flag, same pattern as
# tools._common._ACTIVE_CONTENT_ID_BY_SESSION: the conversation_item_added
# handler reads it to attribute coach turns in sessions.db, and the tool
# body uses it as a double-fire guard.
_COACH_ACTIVE_SESSIONS: set[str] = set()


def mark_coach_active(session_id: str | None) -> None:
    if session_id:
        _COACH_ACTIVE_SESSIONS.add(session_id)


def is_coach_active(session_id: str | None) -> bool:
    return bool(session_id) and session_id in _COACH_ACTIVE_SESSIONS


def clear_coach_active(session_id: str | None) -> None:
    if session_id:
        _COACH_ACTIVE_SESSIONS.discard(session_id)


def resolve_event_agent(
    session_id: str | None,
    *,
    current_agent_is_main: bool | None = None,
    tool_name: str | None = None,
) -> str | None:
    """Attribute a session event to the coach or the main agent (None).

    Deliberately NOT flag-only: `complete()` can resolve (and the tool body
    clear the flag) before LiveKit drains the final tool's
    function_tools_executed / conversation_item_added callbacks, so a
    flag-at-fire-time check mis-tags the coach's closing rows. The coach's
    own finish tool is coach-owned by name, and message rows are
    coach-owned while the session's current agent is still the task —
    both independent of flag-clear timing.
    """
    if tool_name == "finish_coaching":
        return COACH_AGENT_NAME
    if current_agent_is_main is False:
        return COACH_AGENT_NAME
    return COACH_AGENT_NAME if is_coach_active(session_id) else None


def load_profile_card() -> dict:
    from knowledge import user_store

    return user_store.get_profile_card(db_path=user_store.DB_PATH)


def load_topic_card(content_id: str) -> dict:
    from knowledge import store as raw_store

    return raw_store.get_topic_card(content_id, db_path=raw_store.DB_PATH)


def build_coach_instructions(
    *,
    user_ask: str,
    profile: dict,
    topic: dict,
    thread_tail: list[str],
) -> str:
    """Assemble the coach's full instructions: coach_v1 body + constructed context."""
    body = get_prompt("articulation", settings.articulation_coach_prompt_label)
    parts = [body, ""]
    if profile:
        parts.append(compose_profile_card_message(profile))
    if topic:
        parts.append(compose_topic_card_message(topic))
    if thread_tail:
        parts.append("Recent conversation:\n" + "\n".join(thread_tail))
    parts.append(f'The user\'s apply request: "{user_ask}"')
    return "\n\n".join(parts)


def normalize_outcome(
    raw: dict | None, *, fallback_status: str = "interrupted"
) -> dict:
    """Coerce a coach outcome into the {user_articulation, target, status} contract."""
    raw = raw or {}
    status = raw.get("status")
    if status not in VALID_STATUSES:
        status = fallback_status
    return {
        "user_articulation": str(raw.get("user_articulation") or ""),
        "target": str(raw.get("target") or ""),
        "status": status,
    }


class ArticulationCoachTask(AgentTask[dict]):
    """LLM-driven coaching sub-conversation; completes via finish_coaching.

    Must stay LLM-driven (the text-input path bypasses
    on_user_turn_completed) and must carry at least one tool (a toolless
    activity makes the session LLM send parallel_tool_calls with no tools,
    which OpenAI rejects) — both measured in the 2026-07-08 contract spike.
    """

    def __init__(
        self,
        instructions: str,
        tts: NotGivenOr[lk_tts.TTS | None] = NOT_GIVEN,
    ) -> None:
        super().__init__(instructions=instructions, tts=tts)

    async def on_enter(self) -> None:
        self.session.generate_reply(
            instructions="Run move 1 now: ask the grounding transfer question."
        )

    @function_tool()
    async def finish_coaching(
        self,
        context: RunContext,
        user_articulation: str,
        target: str,
        status: str,
    ) -> str:
        """Finish the coaching dialogue and hand the session back.

        Call exactly once, as your last act: user_articulation is the user's
        application restated from their own words, target is what they applied
        the content to, status is "done" or "deflected".
        """
        outcome = normalize_outcome(
            {
                "user_articulation": user_articulation,
                "target": target,
                "status": status,
            },
            fallback_status="done",
        )
        logger.info("coach finish_coaching: %s", outcome)
        if not self.done():
            self.complete(outcome)
        return "coaching finished"
