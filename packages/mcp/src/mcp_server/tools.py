"""Pure handlers for MCP tools. FastMCP wrappers live in app.py."""

from datetime import date as date_t
from datetime import datetime
from pathlib import Path
from typing import Any

from core import briefs as _briefs
from core import notes as _notes
from knowledge import store, vector_store

from ._internal.uri import build_article_uri

# Voice sessions were deferred in Phase 1 because `vector_store.SearchResult`
# did not surface `session_id`, so any `session://transcript/...` URI we could
# build here would not resolve via the `session_transcript` resource. Phase 2
# extended `SearchResult` with `session_id`, so "sessions" is re-enabled here
# and we build URIs from the real session id (not the title — that was the
# Phase 1 bug). Hits without a `session_id` are still dropped defensively.
_VALID_SOURCES = {"articles", "notes", "sessions", "wiki"}
_K_MAX = 50


def search_knowledge(
    *,
    query: str,
    sources: list[str] | None = None,
    k: int = 10,
    since: str | None = None,
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    """Tool: search_knowledge — fan-out semantic search across articles, notes, sessions, and wiki.

    Returns URIs only; the caller resolves full content via the resource layer.

    Args:
        query: free-text search.
        sources: subset of ["articles", "notes", "sessions", "wiki"]; default all.
        k: top-k results (max 50).
        since: ISO date — filters articles by stored_at; notes/sessions/wiki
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

    if "articles" in sources:
        # Vector search returns chunk-level hits; one article can surface
        # multiple chunks with the same content_id. Dedupe so each article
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
                    "uri": build_article_uri(row.source_key, row.content_id),
                    "score": 1.0 - hit.distance,
                    "title": hit.title or row.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "article",
                }
            )

    if "sessions" in sources:
        # One session may surface multiple chunks in the top-k — dedupe by
        # session_id so each session appears at most once. Also drop any hit
        # missing a session_id (defense-in-depth: older entries may not carry
        # the metadata the resource handler needs to resolve the URI).
        seen_session_ids: set[str] = set()
        for hit in vector_store.search_conversations(query, n_results=k_eff):
            if hit.session_id is None:
                continue
            if hit.session_id in seen_session_ids:
                continue
            seen_session_ids.add(hit.session_id)
            items.append(
                {
                    "uri": f"session://transcript/{hit.session_id}",
                    "score": 1.0 - hit.distance,
                    "title": hit.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "session",
                }
            )

    if "notes" in sources:
        # `note://daily/<date>` needs the ISO date — the producer carries it in
        # content_date (the title is a human label like "2026 03 10 notes").
        for hit in vector_store.search_notes(query, n_results=k_eff):
            if not hit.content_date:
                continue
            items.append(
                {
                    "uri": f"note://daily/{hit.content_date}",
                    "score": 1.0 - hit.distance,
                    "title": hit.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "note",
                }
            )

    if "wiki" in sources:
        # kp's synthesized entity summaries — resolves via `wiki://{entity_id}`.
        # `search_wiki` returns WikiHit (entity_id + summary), not a chunk row.
        for whit in vector_store.search_wiki(query, n_results=k_eff):
            if not whit.entity_id:
                continue
            items.append(
                {
                    "uri": f"wiki://{whit.entity_id}",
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
    follow-up ``brief://`` resource fetch to recover the title / slug / path.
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
