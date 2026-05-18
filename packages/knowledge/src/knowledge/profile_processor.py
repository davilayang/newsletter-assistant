# src/knowledge/profile_processor.py
# Background processor for the canonical Profile Card.
#
# Triggered (fire-and-forget) from session_store fact-write paths
# (add_fact / update_fact / remove_fact). Reads raw facts + the current
# canonical card, calls a cheap sub-agent to normalise into the controlled
# vocabulary (PROFILE_ATTRIBUTES), and persists via apply_profile_diff.
#
# Lives in `knowledge/` so the data-layer hook in session_store can call
# it without crossing package boundaries (knowledge is the only shared
# data package; agent and frontend both import it). The LLM-call is
# injected at runtime — the default lazily imports agent.sub_agent so
# this module does NOT depend on `agent` at import time.
#
# Promote to `knowledge-pipeline` once that repo's async memory layer
# matures — canonical home for processor-derived memory products.

import asyncio
import json
import logging

from collections.abc import Awaitable, Callable
from pathlib import Path

from knowledge import session_store
from knowledge.profile_vocab import PROFILE_ATTRIBUTES

logger = logging.getLogger(__name__)

GENERATOR_VERSION = "v1.0"

_CANONICALISE_INSTRUCTION = (
    "You normalise a list of raw user-stated facts into a compact canonical "
    "profile card. Output ONLY a JSON object whose keys are drawn from this "
    "controlled vocabulary: " + ", ".join(sorted(PROFILE_ATTRIBUTES)) + ". "
    "Each value is a short human-readable phrase summarising the user across "
    "all facts for that attribute. Omit attributes you have no evidence for. "
    "No prose, no explanation — JSON object only."
)


async def _default_llm_canonicalise(
    facts_text: str, current_card: dict[str, str]
) -> dict[str, str]:
    """Call the sub-agent LLM to canonicalise facts → Profile Card dict."""
    from agent.sub_agent import sub_agent_call

    payload = (
        "Current canonical card (may be empty):\n"
        f"{json.dumps(current_card, indent=2)}\n\n"
        "Raw user-stated facts:\n"
        f"{facts_text}"
    )
    result = await sub_agent_call(
        content=payload,
        instruction=_CANONICALISE_INSTRUCTION,
        caller_name="profile_processor",
        temperature=0.1,
        max_completion_tokens=500,
    )
    return json.loads(result.text)


async def regenerate_profile_card(
    *,
    db_path: Path | None = None,
    user_subject: str = "user",
    generator_version: str = GENERATOR_VERSION,
    llm_fn: Callable[
        [str, dict[str, str]], Awaitable[dict[str, str]]
    ] = _default_llm_canonicalise,
) -> dict[str, str]:
    """Regenerate the canonical Profile Card from currently-valid facts.

    Returns the new card. Raises ValueError if the LLM emits a key outside
    PROFILE_ATTRIBUTES (all-or-nothing — corruption of canonical profile is
    high-cost).
    """
    path = db_path or session_store.DB_PATH

    facts = session_store.list_facts(subject=user_subject, db_path=path)
    current = session_store.get_profile_card(user_subject=user_subject, db_path=path)

    if not facts and not current:
        return {}

    facts_text = "\n".join(f"- {f.relation}: {f.object}" for f in facts)
    new_card = await llm_fn(facts_text, current)

    unknown = set(new_card.keys()) - PROFILE_ATTRIBUTES
    if unknown:
        raise ValueError(
            f"profile processor emitted unknown attribute(s): {sorted(unknown)}"
        )

    session_store.apply_profile_diff(
        new_card,
        source_fact_ids=[f.id for f in facts],
        generator_version=generator_version,
        user_subject=user_subject,
        db_path=path,
    )
    return new_card


def schedule_regeneration(db_path: Path | None = None) -> None:
    """Fire-and-forget wrapper around regenerate_profile_card.

    Called from the session_store fact-write hooks so the user-facing
    write returns immediately (no voice-turn latency cost). Tolerates
    being called from sync code with no running event loop — in that
    case it runs the coroutine in a background thread.
    """
    path = db_path or session_store.DB_PATH

    async def _run() -> None:
        try:
            await regenerate_profile_card(db_path=path)
        except Exception:
            logger.warning("profile card regeneration failed", exc_info=True)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None:
        loop.create_task(_run())
        return

    import threading

    def _thread_target() -> None:
        asyncio.run(_run())

    threading.Thread(target=_thread_target, daemon=True).start()
