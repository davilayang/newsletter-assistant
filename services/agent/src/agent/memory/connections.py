# src/agent/memory/connections.py
# Cross-content retrieval for the connection lens.
#
# ── What this module is for ──────────────────────────────────────────────────
# When the user is reading something and asks "does this relate to anything
# we've discussed?", the connection lens fires. That lens needs concrete past
# notes/articles to cite as bridges — not vague semantic recall, but actual
# items pulled from the user's own corpus + notes.
#
# `find_connections(content_id)` is the function that retrieves those items.
# It answers exactly one question:
#
#     "Given the piece of content the user is currently engaging with,
#      what other notes or articles in their store are similar?"
#
# It is NOT the same as the user-facing `recall` tool (different intent —
# recall serves an explicit user question; this serves the lens implicitly).
#
# ── Phase 1 status: NOT YET WIRED ────────────────────────────────────────────
# This helper is implemented and tested in isolation, but `inject_per_turn`
# does not call it yet. The connection lens currently runs on the LLM's
# semantic intuition alone. Wiring it up requires tracking the
# "current content" id on NewsletterAssistant — deferred to Phase 1.5.
#
# ── Why this file is deliberately bare ───────────────────────────────────────
# The sibling `knowledge-pipeline` repo already implements a sophisticated
# retrievers package (Cosine/Hybrid/Rerank/RRF fusion + dedup/reorder). When
# Phase 1.5 lands the integration, the BODY of `find_connections` gets
# replaced with a call into that package; the public signature stays the
# same so callers don't change. Two known correctness bugs (see function
# docstring) are accepted in the Phase 1 stub because they require touching
# vector_store.SearchResult to fix properly — work that belongs in the
# retrievers integration, not here.
#
# Spec ref: §6.10, §12 (Phase 1.5 — Retrieval integration).
# ─────────────────────────────────────────────────────────────────────────────

import logging

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from knowledge import store as raw_store
from knowledge import vector_store

logger = logging.getLogger(__name__)


@dataclass
class ConnectionResult:
    """One past note or article found related to a current content item.

    Returned in a list by `find_connections`, sorted by ascending distance
    (most similar first). Designed for direct interpolation into the
    connection lens system message — the LLM cites these by `title` and
    optionally `url`, paraphrasing from `snippet`.
    """

    title: str = field(
        metadata={
            "description": (
                "Display title. For articles: the original title. For notes: "
                "the date string (YYYY-MM-DD) of the daily notes file."
            )
        }
    )
    url: str | None = field(
        metadata={
            "description": (
                "Article URL when available; None for notes (which don't "
                "have URLs — they live as local markdown files)."
            )
        }
    )
    author: str | None = field(
        metadata={
            "description": "Article author when available; None for notes and articles without bylines."
        }
    )
    snippet: str = field(
        metadata={
            "description": (
                "First ~300 chars of the matched chunk, stripped. Empty "
                "string when no chunk text is available."
            )
        }
    )
    distance: float = field(
        metadata={
            "description": (
                "Cosine distance between query and matched chunk (lower = "
                "closer). Used for sort order, not user-facing."
            )
        }
    )
    source: str = field(
        metadata={
            "description": "Origin store: 'article' (raw_store / ChromaDB articles) or 'note' (markdown notes)."
        }
    )


def find_connections(
    content_id: str,
    *,
    k: int = 5,
    recency_days: int = 90,
    content_text: str | None = None,
) -> list[ConnectionResult]:
    """Retrieve past notes/articles similar to the content at `content_id`.

    Intended caller: the connection lens (when the user says "does this
    relate to anything we've discussed?"). The returned items become
    citation bridges the LLM weaves into its reply.

    Args:
        content_id:
            Identifier of the current content the user is engaging with —
            an internal hash from `raw_store.make_content_id()`. Used both
            as the query source (to fetch title + body for embedding) AND
            as the self-exclusion key.
        k:
            Maximum number of results returned. Defaults to 5.
        recency_days:
            Drop NOTES older than this many days. **NOTE: does not filter
            articles** — see Phase 1 limitations below. Defaults to 90.
        content_text:
            Optional override for the embedding query. When provided, this
            text is embedded instead of looking up the content_id in
            raw_store. Useful for testing or when the caller already has
            the text in hand.

    Returns:
        list[ConnectionResult] sorted by ascending distance (most similar
        first), capped at `k`. Empty list is a valid answer (no related
        content found, or content_id couldn't be resolved).

    Phase 1 status:
        IMPLEMENTED but NOT YET WIRED into `inject_per_turn`. The
        connection lens currently runs without retrieval context — Phase
        1.5 will plumb this in alongside the knowledge-pipeline retrievers
        integration. This function is callable from a REPL or tests today
        for ad-hoc inspection.

    Known Phase 1 limitations (fixed in Phase 1.5):
        - **Self-exclusion is incorrect.** Compares `hit.url` to
          `content_id`, but these live in different namespaces — content_id
          is an internal hash; url is the article URL. The caller's own
          article will currently appear in its own connections list. Fix
          requires adding `content_id` to vector_store.SearchResult from
          chunk metadata and comparing on it.
        - **Recency filter applies to notes only.** Note titles are date
          strings (YYYY-MM-DD) so they parse cleanly; article hits have no
          accessible timestamp on SearchResult and pass through regardless
          of age. Fix requires plumbing article `created_at` through the
          retriever.

    Phase 1.5 swap path:
        The entire body of this function will be replaced with a single
        call into the knowledge-pipeline `retrievers` package once that
        integration lands. Caller signature stays identical; lens
        behaviour automatically improves with no agent-side changes.
    """
    # SWAP POINT — Phase 1.5 replaces everything below with a call into
    # knowledge-pipeline.retrievers. Keep the input/output contract stable.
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
