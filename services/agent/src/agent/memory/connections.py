# src/agent/memory/connections.py
# Thin connection-finder for the connection lens. Phase 1.5 swap-point.

import logging

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from knowledge import store as raw_store
from knowledge import vector_store

logger = logging.getLogger(__name__)


@dataclass
class ConnectionResult:
    title: str
    url: str | None
    author: str | None
    snippet: str
    distance: float
    source: str  # 'article' | 'note'


def find_connections(
    content_id: str,
    *,
    k: int = 5,
    recency_days: int = 90,
    content_text: str | None = None,
) -> list[ConnectionResult]:
    """Find past notes/articles related to a given content_id.

    Strategy (Phase 1, intentionally simple):
      1. Resolve query text — use provided content_text, else look up the
         content's title + first ~500 chars from raw_store.
      2. Vector-search over notes and indexed articles.
      3. Filter to last `recency_days`; drop older notes (note titles are
         date strings, so we can parse them; article hits are kept).
      4. Skip self (hits with url == content_id).
      5. Return top-k by raw distance.

    SWAP POINT: Phase 1.5 replaces this body with a call to knowledge-pipeline's
    retrievers package. Caller signature stays the same; lens behaviour
    automatically improves. See spec §6.10 and §12 (Phase 1.5).

    Known Phase 1 limitations (Phase 1.5 should fix):
      - Self-exclusion compares `hit.url` to `content_id`, but in production
        these live in different namespaces (content_id is an internal hash;
        url is the article URL). The caller's article will currently appear
        in its own connections list. Fix in Phase 1.5 by adding `content_id`
        to vector_store.SearchResult from chunk metadata and comparing on it.
      - `recency_days` only filters notes (whose titles are date strings).
        Article hits pass through regardless of age. Fix in Phase 1.5 by
        plumbing `created_at` from the article store through the retriever.
    """
    # SWAP POINT — replace body below with knowledge-pipeline retrievers call
    query_text = content_text
    if query_text is None:
        cached = raw_store.get_content_by_id(content_id)
        if cached is None:
            logger.warning("find_connections: content_id %s not found", content_id)
            return []
        query_text = (cached.title or "") + "\n" + (cached.content_md or "")[:500]

    if not query_text.strip():
        return []

    article_hits = vector_store.search(query_text, n_results=k * 2)
    note_hits = vector_store.search_notes(query_text, n_results=k)

    # Recency filter — drop notes whose date title is older than cutoff
    cutoff = datetime.now(tz=timezone.utc) - timedelta(days=recency_days)

    def _is_recent(hit) -> bool:  # type: ignore[no-untyped-def]
        if getattr(hit, "source", None) != "note":
            return True  # only notes have date titles to parse
        try:
            note_date = datetime.strptime(hit.title, "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
        except (ValueError, TypeError):
            return True  # don't drop on parse failure
        return note_date >= cutoff

    all_hits = [h for h in list(article_hits) + list(note_hits) if _is_recent(h)]
    # Skip self — don't recommend the article being read as a connection
    all_hits = [h for h in all_hits if getattr(h, "url", None) != content_id]
    all_hits.sort(key=lambda h: h.distance)

    results: list[ConnectionResult] = []
    for h in all_hits[:k]:
        results.append(
            ConnectionResult(
                title=h.title or "Untitled",
                url=getattr(h, "url", None),
                author=getattr(h, "author", None),
                snippet=(h.chunk[:300].strip() if getattr(h, "chunk", None) else ""),
                distance=h.distance,
                source=getattr(h, "source", "article"),
            )
        )
    return results
