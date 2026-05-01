"""Pure handler for the `search_knowledge` tool. FastMCP wrapper lives in app.py."""

from datetime import date as date_t
from datetime import datetime
from pathlib import Path
from typing import Any

from knowledge import store, vector_store

from .uri import build_article_uri

_VALID_SOURCES = {"articles", "sessions", "notes"}
_K_MAX = 50


def search_knowledge(
    *,
    query: str,
    sources: list[str] | None = None,
    k: int = 10,
    since: str | None = None,
    db_path: Path = store.DB_PATH,
    chroma_path: Path = vector_store.CHROMA_PATH,
) -> dict[str, Any]:
    """Tool: search_knowledge — fan-out semantic search across articles, sessions, notes.

    Returns URIs only; the caller resolves full content via the resource layer.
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
        for hit in vector_store.search(query, n_results=k_eff, chroma_path=chroma_path):
            row = (
                store.get_content_by_url(hit.url, db_path=db_path) if hit.url else None
            )
            if row is None:
                continue
            if since_date and row.stored_at and row.stored_at.date() < since_date:
                continue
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
        for hit in vector_store.search_conversations(
            query, n_results=k_eff, chroma_path=chroma_path
        ):
            items.append(
                {
                    "uri": _session_uri_from_metadata(hit.chunk, hit.title),
                    "score": 1.0 - hit.distance,
                    "title": hit.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "session",
                }
            )

    if "notes" in sources:
        for hit in vector_store.search_notes(
            query, n_results=k_eff, chroma_path=chroma_path
        ):
            items.append(
                {
                    "uri": f"note://daily/{hit.title}",
                    "score": 1.0 - hit.distance,
                    "title": hit.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "note",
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


def _session_uri_from_metadata(chunk: str, title: str) -> str:
    # SearchResult dataclass doesn't surface session_id directly; fall back to title.
    # Phase 2 should extend SearchResult to carry session_id explicitly.
    return f"session://transcript/{title}"
