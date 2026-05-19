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
    facts_text: str,
    current_card: dict[str, str],
    triggering_trace_id: str | None = None,
) -> dict[str, str]:
    """Call the sub-agent LLM to canonicalise facts → Profile Card dict.

    `triggering_trace_id`: when set, the Langfuse
    `sub_agent:profile_processor` observation pins to that turn trace
    instead of whatever turn happens to be active when the regen
    completes. Daemon-thread regens must pass this; live in-loop calls
    can omit and rely on the `_last_turn_trace_id` fallback in
    `add_sub_agent_observation`.
    """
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
        trace_id=triggering_trace_id,
    )
    return _parse_card_json(result.text)


def _parse_card_json(text: str) -> dict[str, str]:
    """Parse the sub-agent's JSON response into a Profile Card dict.

    Tries `json.loads` directly first; on failure, strips a single leading
    ```json (or plain ```) prefix and trailing ``` suffix and retries. This
    is a stopgap for models that ignore "output JSON only" and wrap the body
    in a markdown fence — the principled fix is provider-native structured
    output (see memory: project_structured_output_subagent).
    """
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    unfenced = stripped.removeprefix("```json").removeprefix("```").strip()
    unfenced = unfenced.removesuffix("```").strip()
    return json.loads(unfenced)


# Per-db_path lock to serialise concurrent regenerations. Two simultaneous
# regens would each read the same `current` snapshot, each call the LLM,
# and both write — racing on the partial unique index and risking thrashing
# values (the LLM is non-deterministic). The lock keeps the second regen
# waiting until the first commits; the second then reads the just-updated
# state and usually no-ops via `apply_profile_diff`'s idempotency check.
_regen_locks: dict[Path, asyncio.Lock] = {}


def _regen_lock_for(path: Path) -> asyncio.Lock:
    lock = _regen_locks.get(path)
    if lock is None:
        lock = asyncio.Lock()
        _regen_locks[path] = lock
    return lock


async def regenerate_profile_card(
    *,
    db_path: Path | None = None,
    user_subject: str = "user",
    generator_version: str = GENERATOR_VERSION,
    llm_fn: Callable[..., Awaitable[dict[str, str]]] = _default_llm_canonicalise,
    triggering_trace_id: str | None = None,
) -> dict[str, str]:
    """Regenerate the canonical Profile Card from currently-valid facts.

    Serialised per `db_path` so bursts of fact writes don't race in the
    sub-agent + DB layer. Returns the new card. Raises ValueError if the
    LLM emits a key outside PROFILE_ATTRIBUTES (all-or-nothing — corruption
    of canonical profile is high-cost).

    `triggering_trace_id` is forwarded to the LLM call site so the
    Langfuse observation pins to the turn that scheduled this regen
    rather than whichever turn is current when the regen completes.
    """
    path = db_path or session_store.DB_PATH

    async with _regen_lock_for(path):
        facts = session_store.list_facts(subject=user_subject, db_path=path)
        current = session_store.get_profile_card(
            user_subject=user_subject, db_path=path
        )

        if not facts and not current:
            return {}

        facts_text = "\n".join(f"- {f.relation}: {f.object}" for f in facts)
        new_card = await llm_fn(
            facts_text, current, triggering_trace_id=triggering_trace_id
        )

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


# Strong refs to in-flight fire-and-forget tasks — Python 3.13 GCs
# unreferenced tasks before they complete, dropping the work silently.
_inflight_regen_tasks: set[asyncio.Task] = set()

# Observability indirection: the agent layer registers a callable here so
# `schedule_regeneration` can snapshot the triggering turn's Langfuse
# trace_id at scheduling time (sync caller context), then forward it
# through the daemon thread / asyncio task to the sub-agent observation.
# Keeps `knowledge/` free of any direct dependency on `agent/tracing`
# while still letting the regen attribute its work to the turn that
# caused it.
_trace_id_provider: Callable[[], str | None] | None = None


def register_trace_id_provider(fn: Callable[[], str | None] | None) -> None:
    """Wire a trace_id provider for background regens.

    The provider is called synchronously inside `schedule_regeneration`
    so the returned value reflects the caller's turn, NOT whatever turn
    becomes active by the time the regen completes. Pass `None` to
    clear (used in tests). Idempotent — last writer wins.
    """
    global _trace_id_provider
    _trace_id_provider = fn


def schedule_regeneration(db_path: Path | None = None) -> None:
    """Fire-and-forget wrapper around regenerate_profile_card.

    Called from the session_store fact-write hooks so the user-facing
    write returns immediately (no voice-turn latency cost). Tolerates
    being called from sync code with no running event loop — in that
    case it runs the coroutine in a daemon thread. Note: the daemon
    thread dies with the parent process, so short-lived callers (one-
    shot CLI scripts) won't see regen complete; call
    `regenerate_profile_card` synchronously in that case.

    If a trace_id provider was registered (via
    `register_trace_id_provider`), the triggering turn's trace_id is
    snapshotted here — BEFORE the task / thread is scheduled — and
    forwarded into the regen so the Langfuse observation attaches to
    the correct turn.
    """
    path = db_path or session_store.DB_PATH
    snapshot_trace_id = _trace_id_provider() if _trace_id_provider else None

    async def _run() -> None:
        try:
            await regenerate_profile_card(
                db_path=path,
                triggering_trace_id=snapshot_trace_id,
            )
        except Exception:
            logger.warning("profile card regeneration failed", exc_info=True)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None:
        task = loop.create_task(_run())
        _inflight_regen_tasks.add(task)
        task.add_done_callback(_inflight_regen_tasks.discard)
        return

    import threading

    def _thread_target() -> None:
        asyncio.run(_run())

    threading.Thread(target=_thread_target, daemon=True).start()
