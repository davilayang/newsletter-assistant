# src/frontend/data.py
# Async data layer — thin facade over store modules.
#
# All database I/O goes through this module so that frontend code
# (page.py, research.py) never imports store modules directly.
# Benefits: cascading deletes in one place, single import point,
# and a future hook for caching or batching.

from __future__ import annotations

import logging

from datetime import date

from core import briefs as _briefs
from core import notes as _notes
from knowledge import research_store, session_store, store, user_store, vector_store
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


# ── Research sessions (research.db) ─────────────────────────────────────────


async def get_research_previews(
    limit: int,
) -> list[research_store.SessionPreview]:
    """Fetch recent research sessions with first-question previews."""
    return await run.io_bound(research_store.get_recent_sessions_with_preview, limit)


async def get_research_session(
    session_id: str,
) -> research_store.SessionRow | None:
    """Fetch a single research session."""
    return await run.io_bound(research_store.get_session, session_id)


async def create_research_session(provider: str = "gemini") -> str:
    """Create a new research session, return its ID."""
    return await run.io_bound(research_store.create_session, provider)


async def update_research_session(
    session_id: str,
    *,
    claude_session: str | None = None,
) -> None:
    """Update research session fields."""
    await run.io_bound(
        research_store.update_session, session_id, claude_session=claude_session
    )


async def delete_research_session(session_id: str) -> None:
    """Delete a research session."""
    await run.io_bound(research_store.delete_session, session_id)


# ── Research contexts ────────────────────────────────────────────────────────


async def get_research_contexts(
    session_id: str,
) -> list[research_store.ContextRow]:
    """Fetch contexts for a research session."""
    return await run.io_bound(research_store.get_contexts, session_id)


async def add_research_context(
    session_id: str,
    *,
    context_type: str,
    title: str,
    source_id: str | None = None,
    url: str | None = None,
    content_preview: str | None = None,
) -> int:
    """Add a context to a research session."""
    return await run.io_bound(
        research_store.add_context,
        session_id,
        context_type=context_type,
        title=title,
        source_id=source_id,
        url=url,
        content_preview=content_preview,
    )


async def remove_research_context(context_id: int) -> None:
    """Remove a context from a research session."""
    await run.io_bound(research_store.remove_context, context_id)


# ── Research messages ────────────────────────────────────────────────────────


async def get_research_messages(
    session_id: str,
) -> list[research_store.MessageRow]:
    """Fetch chat messages for a research session."""
    return await run.io_bound(research_store.get_messages, session_id)


async def add_research_message(
    session_id: str,
    role: str,
    content: str,
    *,
    document_id: int | None = None,
) -> int:
    """Persist a chat message to a research session. Returns the message ID."""
    return await run.io_bound(
        research_store.add_message,
        session_id,
        role,
        content,
        document_id=document_id,
    )


# ── Research documents ───────────────────────────────────────────────────────


async def get_research_documents(
    session_id: str,
) -> list[research_store.DocumentRow]:
    """Fetch output documents for a research session."""
    return await run.io_bound(research_store.get_documents, session_id)


async def get_latest_research_document(
    session_id: str,
) -> research_store.DocumentRow | None:
    """Fetch the most recent document for a research session."""
    return await run.io_bound(research_store.get_latest_document, session_id)


async def add_research_document(
    session_id: str,
    file_path: str,
    content: str,
    *,
    title: str | None = None,
) -> int:
    """Save a new research output document. Returns the document ID."""
    return await run.io_bound(
        research_store.add_document, session_id, file_path, content, title=title
    )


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
