"""Pure handlers for MCP tools. FastMCP wrappers live in app.py."""

from datetime import date as date_t
from datetime import datetime
from pathlib import Path
from typing import Any

from core import briefs as _briefs
from core import notes as _notes
from knowledge import session_store, store, vector_store

from ._internal.uri import piece_uri

_VALID_SOURCES = {"corpus", "notes", "sessions", "wiki"}
_K_MAX = 50


def search_knowledge(
    *,
    query: str,
    sources: list[str] | None = None,
    k: int = 10,
    since: str | None = None,
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    """Tool: search_knowledge — fan-out semantic search across corpus items, notes, sessions, and wiki.

    Returns URIs only; the caller resolves full content via the resource layer.

    Args:
        query: free-text search.
        sources: subset of ["corpus", "notes", "sessions", "wiki"]; default all.
            ``corpus`` is one saved item in corpus.db, whatever its medium (article, talk, podcast, paper).
        k: top-k results (max 50).
        since: ISO date — filters corpus items by stored_at; notes/sessions/wiki
            are not currently filtered (Phase 2).
    """
    sources = sources or list(_VALID_SOURCES)
    invalid = set(sources) - _VALID_SOURCES
    if invalid:
        raise ValueError(
            f"unknown sources: {sorted(invalid)}; valid: {sorted(_VALID_SOURCES)}"
        )

    k_eff = min(max(k, 1), _K_MAX)
    since_date = _parse_since(since)

    items: list[dict[str, Any]] = []

    if "corpus" in sources:
        # Vector search returns chunk-level hits; one corpus item can surface
        # multiple chunks with the same content_id. Dedupe so each item
        # appears at most once. The producer keys chunks by content_id (the
        # corpus id) and does not carry url/author, so resolve by id.
        seen_ids: set[str] = set()
        for hit in vector_store.search(query, n_results=k_eff):
            if not hit.content_id or hit.content_id in seen_ids:
                continue
            row = store.get_content_by_id(hit.content_id, db_path=db_path)
            if row is None:
                continue
            if since_date and row.stored_at and row.stored_at.date() < since_date:
                continue
            seen_ids.add(hit.content_id)
            items.append(
                {
                    "uri": piece_uri("corpus", row.content_id),
                    "score": 1.0 - hit.distance,
                    "title": hit.title or row.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "corpus",
                }
            )

    if "sessions" in sources:
        # One session may surface multiple chunks in the top-k — dedupe by
        # session_id so each session appears at most once. Drop a hit with no
        # session_id, or whose session is no longer stored (sessions.db is
        # prunable and the index outlives it): its URI could not resolve.
        seen_session_ids: set[str] = set()
        for hit in vector_store.search_conversations(query, n_results=k_eff):
            if hit.session_id is None or hit.session_id in seen_session_ids:
                continue
            seen_session_ids.add(hit.session_id)
            try:
                stored = session_store.get_session(hit.session_id)
            except ValueError:  # a row that does not parse cannot be opened either
                stored = None
            if stored is None:
                continue
            items.append(
                {
                    "uri": piece_uri("session", hit.session_id),
                    "score": 1.0 - hit.distance,
                    "title": hit.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "session",
                }
            )

    if "notes" in sources:
        # The producer's source_ref is `local:<note file name>`; the file stem
        # is the note id. Dedupe chunks of one note, and drop a hit whose note
        # does not read back: the producer indexes any `*.md`, including files
        # outside the per-note naming the note resource accepts.
        seen_note_ids: set[str] = set()
        for hit in vector_store.search_notes(query, n_results=k_eff):
            note_id = hit.source_ref.removeprefix("local:").removesuffix(".md")
            if note_id in seen_note_ids or _notes.read_note(note_id) is None:
                continue
            seen_note_ids.add(note_id)
            items.append(
                {
                    "uri": piece_uri("note", note_id),
                    "score": 1.0 - hit.distance,
                    "title": hit.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "note",
                }
            )

    if "wiki" in sources:
        # kp's synthesized entity summaries, one per entity.
        # `search_wiki` returns WikiHit (entity_id + summary), not a chunk row.
        for whit in vector_store.search_wiki(query, n_results=k_eff):
            if not whit.entity_id:
                continue
            items.append(
                {
                    "uri": piece_uri("wiki", whit.entity_id),
                    "score": 1.0 - whit.distance,
                    "title": whit.title,
                    "snippet": (whit.summary or "")[:200],
                    "kind": "wiki",
                }
            )

    items.sort(key=lambda d: d["score"], reverse=True)
    items = items[:k_eff]

    return {
        "items": items,
        "cursor": None,
        "total_estimate": len(items),
    }


def _parse_since(since: str | None) -> date_t | None:
    if since is None:
        return None
    return datetime.fromisoformat(since).date()


def update_brief_status(
    *,
    brief_id: str,
    status: str,
    briefs_dir: Path | None = None,
) -> dict[str, Any]:
    """Pure handler — see ``app.update_brief_status`` for the public contract.

    Forwards the post-write ``BriefRow`` metadata so callers don't need a
    follow-up brief resource fetch to recover the title / slug / path.
    Body is omitted to keep the response light; refetch via the resource if
    needed.
    """
    row = _briefs.update_brief(brief_id, status=status, briefs_dir=briefs_dir)
    if row is None:
        raise LookupError(f"brief not found: {brief_id}")
    return {
        "brief_id": row.brief_id,
        "slug": row.slug,
        "title": row.title,
        "status": row.status,
        "drafted_at": row.drafted_at.isoformat(),
        "path": str(row.path),
    }


def update_note_content(
    *,
    note_id: str,
    old_str: str,
    new_str: str,
    notes_dir: Path | None = None,
) -> dict[str, Any]:
    """Pure handler — see ``app.update_note_content`` for the public contract.

    Forwards ``match_count=1`` + ``bytes_delta`` alongside the path so the
    LLM can confirm the patch landed without a follow-up fetch. Translates
    the "no note for this id" sentinel (None from core) into a
    ``LookupError`` so the LLM gets a clear self-correctable signal.
    """
    path = _notes.update_note_content(
        note_id=note_id,
        old_str=old_str,
        new_str=new_str,
        notes_dir=notes_dir,
    )
    if path is None:
        raise LookupError(f"no note for id: {note_id}")
    return {
        "note_id": note_id,
        "path": str(path),
        "match_count": 1,
        "bytes_delta": len(new_str) - len(old_str),
    }
