# src/agent/articulation.py
# Articulation bypass — explicit "help me apply this/it" skips the main
# LLM and speaks one transfer question: a targeted articulation prompt at
# the transfer rung of the articulation ladder (the user articulates where
# the content applies to their own work, instead of receiving an essay).
# "Apply" is the user-facing phrase; "transfer" is the same move in the OS
# framing's ladder vocabulary. Mirrors help.py / stop.py shape.
#
# Trigger discipline: STRICT literal PREFIX whitelist after normalisation,
# never a regex — a loose "apply + my project" pattern would re-trigger on
# the user's target reply ("mostly the retrieval part of my project")
# and loop. Loop safety rests entirely on matcher narrowness.

import json
import logging

from core.config import settings
from core.llm import call as llm_call
from core.prompts import get_prompt

from .tools._common import get_active_content_id

logger = logging.getLogger(__name__)


def load_profile_card() -> dict:
    from knowledge import user_store

    return user_store.get_profile_card(db_path=user_store.DB_PATH)


def load_topic_card(content_id: str) -> dict:
    from knowledge import store as raw_store

    return raw_store.get_topic_card(content_id, db_path=raw_store.DB_PATH)


_TRIGGER_PREFIXES: tuple[str, ...] = (
    "help me apply this",
    "help me apply it",
)

NO_CONTENT_MESSAGE = (
    "Happy to help you apply something — fetch an article or episode first, "
    "then say that again."
)

FALLBACK_QUESTION = (
    "Which part of your own work or project would you most want to apply " "this to?"
)


async def transfer_question(user_text: str, session_id: str) -> str:
    """Return the one sentence the bypass should speak for this invocation."""
    content_id = get_active_content_id(session_id)
    if content_id is None:
        return NO_CONTENT_MESSAGE
    try:
        profile = load_profile_card()
        topic = load_topic_card(content_id)
        content = (
            f"User request: {user_text}\n\n"
            f"User profile:\n{json.dumps(profile, indent=1)}\n\n"
            f"Topic card for the content they just consumed:\n"
            f"{json.dumps(topic, indent=1)}"
        )
        result = await llm_call(
            content,
            get_prompt("articulation", settings.articulation_transfer_prompt_label),
            caller_name="articulation_transfer",
            session_id=session_id,
            max_completion_tokens=100,
        )
        # Blank output (rate-limit truncation, empty finish) must never
        # reach session.say("") — that would drop the turn silently.
        return result.text.strip() or FALLBACK_QUESTION
    except Exception:
        logger.warning("articulation subagent failed, using fallback", exc_info=True)
        return FALLBACK_QUESTION


def is_apply_request(user_text: str) -> bool:
    """True iff `user_text` starts with an explicit apply trigger phrase.

    Normalisation: lowercase, strip whitespace. Prefix match so natural
    continuations ("help me apply this to my knowledge os") still fire.
    """
    normalised = user_text.lower().strip()
    return normalised.startswith(_TRIGGER_PREFIXES)
