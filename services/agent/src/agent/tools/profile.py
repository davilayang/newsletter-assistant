# tools/profile.py
# update_profile function tool — manages user profile facts.

import asyncio
import logging

from typing import Literal

from knowledge import session_store
from livekit.agents import RunContext, ToolError, function_tool

logger = logging.getLogger(__name__)

VALID_RELATIONS = {
    "role",
    "project",
    "expertise",
    "curiosity",
    "aspiration",
    "constraint",
    "preference",
}


def _update_profile_impl(
    *,
    action: str,
    text: str,
    relation: str = "project",
    fact_id: int | None = None,
) -> str:
    """Synchronous implementation for testing.

    Raises ToolError on invalid input; the tool wrapper handles async dispatch
    and error propagation to LiveKit.
    """
    if relation not in VALID_RELATIONS:
        raise ToolError(
            f"Unknown relation '{relation}'. Valid: {sorted(VALID_RELATIONS)}"
        )

    db_path = session_store.DB_PATH  # read at call time so monkeypatch works in tests

    if action == "add":
        if not text:
            raise ToolError("text is required for action='add'")
        new_id = session_store.add_fact(relation=relation, object=text, db_path=db_path)
        logger.info("update_profile add: id=%d relation=%s", new_id, relation)
        return f"Added to your profile: {relation} = {text}"

    if action == "update":
        if fact_id is None:
            raise ToolError("fact_id is required for action='update'")
        if not text:
            raise ToolError("text is required for action='update'")
        session_store.update_fact(
            fact_id, relation=relation, object=text, db_path=db_path
        )
        logger.info("update_profile update: id=%d", fact_id)
        return f"Updated your profile: {relation} = {text}"

    if action == "remove":
        if fact_id is None:
            raise ToolError("fact_id is required for action='remove'")
        session_store.remove_fact(fact_id, db_path=db_path)
        logger.info("update_profile remove: id=%d", fact_id)
        return "Removed from your profile."

    raise ToolError(f"Unknown action '{action}'. Use 'add', 'update', or 'remove'.")


@function_tool()
async def update_profile(
    context: RunContext,
    action: Literal["add", "update", "remove"],
    text: str = "",
    relation: str = "project",
    fact_id: int | None = None,
) -> str:
    """Manage the user's profile (role, projects, expertise, curiosity, etc).
    ONLY call when the user explicitly asks ("remember I'm…", "add to my profile…",
    "I'm now working on…", "remove that from my profile").

    Args:
        action: "add" | "update" | "remove"
        text: the fact text — the object of the triplet. Required for
            'add' and 'update'; ignored for 'remove'.
        relation: role | project | expertise | curiosity | aspiration | constraint | preference
        fact_id: required for update/remove
    """
    logger.info(
        "update_profile call: action=%s relation=%s text=%r",
        action,
        relation,
        text,
    )
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(
            None,
            lambda: _update_profile_impl(
                action=action,
                text=text,
                relation=relation,
                fact_id=fact_id,
            ),
        )
    except ToolError:
        raise
    except Exception as exc:
        logger.error("update_profile failed: %s", exc, exc_info=True)
        raise ToolError(f"Profile update failed: {exc}") from exc
    return result
