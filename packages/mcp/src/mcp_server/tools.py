"""Pure handler for the `search_knowledge` tool. FastMCP wrapper lives in app.py."""

from datetime import date as date_t
from datetime import datetime
from pathlib import Path
from typing import Any

from knowledge import store, vector_store

from .uri import build_article_uri

# Phase 1 ships articles + notes only. Voice sessions are deferred to Phase 2:
# `vector_store.SearchResult` does not surface `session_id`, so any
# `session://transcript/...` URI we could build here would not resolve via the
# `session_transcript` resource. Better to omit the source than advertise dead
# links. Phase 2 will extend `SearchResult` and re-enable "sessions" here.
_VALID_SOURCES = {"articles", "notes"}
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
    """Tool: search_knowledge — fan-out semantic search across articles and notes.

    Returns URIs only; the caller resolves full content via the resource layer.
    Voice sessions are not yet searchable here — see the comment on
    `_VALID_SOURCES` for the Phase 2 plan.

    Args:
        query: free-text search.
        sources: subset of ["articles", "notes"]; default all.
        k: top-k results (max 50).
        since: ISO date — filters articles by stored_at; notes are not
            currently filtered (Phase 2).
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
        # multiple chunks with the same URL. Dedupe so each article appears
        # at most once in the results.
        seen_urls: set[str] = set()
        for hit in vector_store.search(query, n_results=k_eff, chroma_path=chroma_path):
            if hit.url in seen_urls:
                continue
            row = (
                store.get_content_by_url(hit.url, db_path=db_path) if hit.url else None
            )
            if row is None:
                continue
            if since_date and row.stored_at and row.stored_at.date() < since_date:
                continue
            seen_urls.add(hit.url)
            items.append(
                {
                    "uri": build_article_uri(row.source_key, row.content_id),
                    "score": 1.0 - hit.distance,
                    "title": hit.title or row.title,
                    "snippet": (hit.chunk or "")[:200],
                    "kind": "article",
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
