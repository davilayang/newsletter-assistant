# src/frontend/data.py
# Async data layer — thin facade over store modules.
#
# All database I/O goes through this module so that frontend code
# (page.py) never imports store modules directly.
# Benefits: cascading deletes in one place, single import point,
# and a future hook for caching or batching.

from __future__ import annotations

import logging

from datetime import date

from core import briefs as _briefs
from core import notes as _notes
from knowledge import session_store, store, user_store, vector_store, wiki_pages
from nicegui import run

log = logging.getLogger(__name__)

# ── Content (raw_store.db) ───────────────────────────────────────────────────


async def get_contents(
    *,
    since: date | None = None,
    scrape_status: str | None = None,
    limit: int | None = None,
) -> list[store.ContentRow]:
    """Fetch contents, optionally filtered by date and other criteria."""
    return await run.io_bound(
        store.get_contents, since=since, scrape_status=scrape_status, limit=limit
    )


async def get_content_by_id(content_id: str) -> store.ContentRow | None:
    """Fetch a single content record by ID."""
    return await run.io_bound(store.get_content_by_id, content_id)


async def count_contents() -> int:
    """Total content count across all dates."""
    return await run.io_bound(store.count_contents)


async def update_content_metadata(
    content_id: str,
    *,
    title: str | None = None,
    author: str | None = None,
    content_date: date | None = None,
) -> None:
    """Update metadata fields on a content record."""
    await run.io_bound(
        store.update_content_metadata,
        content_id,
        title=title,
        author=author,
        content_date=content_date,
    )


async def delete_content(content_id: str) -> None:
    """Delete content from the raw store (source of truth).

    The vector index is producer-owned (knowledge-pipeline); NA can't purge
    it. A stale vector hit may linger until the producer re-ingests from
    backup — accepted as part of the read-only-consumer tradeoff.
    """
    await run.io_bound(store.delete_content, content_id)


# ── Knowledge search (ChromaDB) ─────────────────────────────────────────────


async def search_knowledge(query: str, *, n_results: int = 5) -> list:
    """Semantic search across articles.

    Producer vectors omit url/author — resolve them from raw_store so the
    drawer can render clickable links.
    """
    results = await run.io_bound(vector_store.search, query, n_results=n_results)
    return await run.io_bound(vector_store.enrich_articles, results)


# ── Voice sessions (sessions.db) ────────────────────────────────────────────


async def get_recent_sessions(limit: int) -> list[session_store.SessionRow]:
    """Fetch recent voice sessions with metadata."""
    return await run.io_bound(session_store.get_recent_sessions, limit)


async def get_session_turns(session_id: str) -> list[session_store.TurnRow]:
    """Fetch transcript turns for a session."""
    return await run.io_bound(session_store.get_session_turns, session_id)


async def delete_session(session_id: str) -> None:
    """Delete session from the session store (source of truth).

    The conversation vector index is producer-owned; NA can't purge it (see
    delete_content). A stale hit may linger until the next producer re-ingest.
    """
    await run.io_bound(session_store.delete_session, session_id)


# ── Facts / Profile (sessions.db) ───────────────────────────────────────────


async def list_facts(relations: list[str] | None = None) -> list[user_store.FactRow]:
    """Return facts (currently-valid only) optionally filtered by relation list."""
    return await run.io_bound(user_store.list_facts, relations=relations)


async def add_fact(relation: str, text: str) -> int:
    """Add a fact. Returns new (or existing-idempotent) fact id.

    `text` is the triplet's `object` field at the storage layer. Renamed
    here to avoid shadowing Python's `object` builtin in the facade.
    """
    return await run.io_bound(user_store.add_fact, relation=relation, object=text)


async def update_fact(fact_id: int, *, text: str) -> None:
    """Update a fact's display text."""
    await run.io_bound(user_store.update_fact, fact_id, object=text)


async def remove_fact(fact_id: int) -> None:
    """Hard-delete a fact."""
    await run.io_bound(user_store.remove_fact, fact_id)


# ── Briefs (data/briefs/*.md) ────────────────────────────────────────────────


async def list_briefs(
    *,
    status: str | None = None,
    content_id: str | None = None,
) -> list[_briefs.BriefRow]:
    """List briefs newest-first; thin facade over `core.briefs.list_briefs`."""
    return await run.io_bound(_briefs.list_briefs, status=status, content_id=content_id)


async def read_brief(brief_id: str) -> _briefs.BriefRow | None:
    """Fetch a single brief by id."""
    return await run.io_bound(_briefs.read_brief, brief_id)


async def update_brief(brief_id: str, **patches) -> _briefs.BriefRow | None:
    """Patch fields of an existing brief; thin facade over `core.briefs.update_brief`.

    Raises ValueError on invalid status or empty title/question/body. Callers
    in `briefs_panel.py` MUST wrap calls in try/except — NiceGUI event
    handlers silently swallow uncaught exceptions, so a ValueError would
    never reach the user otherwise.
    """
    return await run.io_bound(_briefs.update_brief, brief_id, **patches)


# ── Notes (data/notes/*.md) ──────────────────────────────────────────────────


async def list_notes() -> list[_notes.NoteRow]:
    """List notes newest-first; thin facade over `core.notes.list_notes`."""
    return await run.io_bound(_notes.list_notes)


async def read_note(note_id: str) -> _notes.NoteRow | None:
    """Fetch a single note by id; thin facade over `core.notes.read_note`."""
    return await run.io_bound(_notes.read_note, note_id)


async def set_note_promote(note_id: str, promote: bool) -> _notes.NoteRow | None:
    """Flip a note's promote flag; thin facade over `core.notes.set_note_promote`."""
    return await run.io_bound(_notes.set_note_promote, note_id, promote)


async def set_note_entities(note_id: str, entities: list[str]) -> _notes.NoteRow | None:
    """Set a note's canonical entity hints; thin facade over
    `core.notes.set_note_entities`. Dedup + 5-cap enforced upstream in core."""
    return await run.io_bound(_notes.set_note_entities, note_id, entities)


async def wiki_suggestions_for_hint(hint: str, n: int = 3) -> list[tuple[str, str]]:
    """Per-hint semantic wiki suggestions: `[(canonical_name, entity_id)]`.

    Empty list on any failure (no wiki collection yet, network hiccup, hint
    too short). Logs at WARNING on failure so ops can see a broken retrieval
    path (OpenAI auth, Chroma disconnect) instead of a silent all-⚠ dialog.
    """

    def _query() -> list[tuple[str, str]]:
        try:
            hits = vector_store.search_wiki(hint, n_results=n)
        except Exception as exc:  # noqa: BLE001 — recall degrades but must signal
            log.warning(
                "wiki_suggestions_for_hint(%r) failed, degrading to no chips: %s",
                hint,
                exc,
            )
            return []
        return [(h.title, h.entity_id) for h in hits if h.title]

    return await run.io_bound(_query)


# ── Promote-canonicalize helpers ─────────────────────────────────────────────


def normalize_name(name: str) -> str:
    """Lowercase + trim + collapse internal whitespace.

    ponytail: manual-sync copy of kp's `normalize_name` at
    knowledge-pipeline/packages/domains/src/domains/wiki/identity.py:31.
    Duplicated because kp is a sibling repo, not a workspace dep. Golden-pair
    test in tests/frontend/test_promote_helpers.py fails loudly if kp changes
    the whitespace contract; silent semantic drift (e.g. Unicode folding)
    stays a known ceiling.
    """
    return " ".join(name.strip().lower().split())


def resolve_name_index() -> dict[str, str]:
    """Map normalized-name → canonical entity name from kp's `resolve.json`.

    Two hops: `entities[eid].name` direct, plus `aliases[alias] → eid →
    entities[eid].name`. Empty dict when resolve.json is absent (kp not
    mounted, pre-bridge checkout, or schema-version mismatch) — dialog
    degrades to all-⚠ hints, never blocks promote.
    """
    resolve = wiki_pages._load_resolve()
    if resolve is None:
        return {}
    entities = resolve.get("entities", {})
    if not isinstance(entities, dict):
        return {}
    aliases = resolve.get("aliases", {})
    out: dict[str, str] = {}
    # Aliases first so a real entity name always overwrites a colliding
    # alias — a legacy alias whose text normalizes to another entity's
    # canonical name must not silently misroute the hint.
    if isinstance(aliases, dict):
        for alias, eid in aliases.items():
            ent = entities.get(eid)
            name = ent.get("name") if isinstance(ent, dict) else None
            if name:
                out[normalize_name(alias)] = name
    for ent in entities.values():
        name = ent.get("name") if isinstance(ent, dict) else None
        if name:
            out[normalize_name(name)] = name
    return out
