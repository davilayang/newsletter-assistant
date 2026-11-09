"""Pure handlers for MCP tools. FastMCP wrappers live in app.py."""

from datetime import date as date_t
from datetime import datetime
from pathlib import Path
from typing import Any

from core import briefs as _briefs
from core import notes as _notes
from knowledge import searcher_client

_VALID_SOURCES = {"corpus", "notes", "sessions", "wiki"}
_K_MAX = 50


def search_knowledge(
    *,
    query: str,
    sources: list[str] | None = None,
    k: int = 10,
    since: str | None = None,
) -> dict[str, Any]:
    """Tool: search_knowledge — semantic search across corpus items, notes,
    sessions, and the entity wiki, answered by kp's searcher.

    Returns URIs only; the caller resolves full content via the resource layer.

    Args:
        query: free-text search.
        sources: subset of ["corpus", "notes", "sessions", "wiki"]; default all.
            ``corpus`` is one saved item in corpus.db, whatever its medium (article, talk, podcast, paper).
        k: top-k results (max 50). Each lane returns up to `k`; the first `k`
            of the ranked answer are kept.
        since: ISO date — keeps items dated on or after it; wiki items have no
            date and are not filtered.

    Raises:
        RuntimeError: the search did not answer ("search is busy" when kp
            refused it as one too many at once, "search is unavailable"
            otherwise), never an empty result standing in for a failure.
    """
    sources = sources or sorted(_VALID_SOURCES)
    invalid = set(sources) - _VALID_SOURCES
    if invalid:
        raise ValueError(
            f"unknown sources: {sorted(invalid)}; valid: {sorted(_VALID_SOURCES)}"
        )
    k_eff = min(max(k, 1), _K_MAX)
    since_date = _parse_since(since)
    try:
        found = searcher_client.search(
            query,
            caller="mcp",
            k=k_eff,
            sources=sources,
            since=since_date.isoformat() if since_date else None,
            # An agentic session can wait; the contract's longest deadline.
            deadline_ms=60000,
        )
    except searcher_client.SearchBusy as exc:
        raise RuntimeError("search is busy, try again shortly") from exc
    except searcher_client.SearchUnavailable as exc:
        raise RuntimeError(f"search is unavailable: {exc}") from exc
    if found["status"] == "unavailable":
        raise RuntimeError("search is unavailable: no lane answered")

    items = [
        {
            "uri": item["uri"],
            "score": item["matched_by"][0]["score"],
            "title": item["title"],
            "snippet": (
                item["passages"][0] if item["passages"] else item["summary"] or ""
            )[:200],
            "kind": item["kind"],
        }
        for item in found["items"][:k_eff]
    ]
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
