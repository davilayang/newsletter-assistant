# src/knowledge/vector_store.py
# Read-only consumer of the shared knowledge-pipeline Chroma.
#
# The producer (knowledge-pipeline `populate_vector_store`) owns all writes:
# it embeds with OpenAI `text-embedding-3-small`@1536 and upserts pre-computed
# vectors into the three collections NA reads (contents, conversations, notes)
# via an HTTP Chroma server. NA only reads. To
# query a collection whose `embedding_function=None`, NA must embed the query
# itself with the SAME model and pass `query_embeddings=`.
#
# Recall is eventually consistent: the shared store refreshes on the producer's
# schedule (re-ingest from backup), not on NA's session/notes writes. NA no
# longer writes or deletes vectors.

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import chromadb

from core.config import settings
from openai import OpenAI

from knowledge import store

COLLECTION_NAME = "contents"
CONVERSATIONS_COLLECTION = "conversations"
NOTES_COLLECTION = "notes"
WIKI_COLLECTION = "wiki"
BRIEFINGS_COLLECTION = "briefings"


@dataclass
class SearchResult:
    chunk: str
    distance: float
    content_id: str = ""
    title: str = ""
    author: str = ""
    url: str = ""
    content_date: str = ""
    source_ref: str = ""
    source: str = "content"
    session_id: str | None = None


@dataclass
class WikiHit:
    """A wiki-summary search hit. Kept separate from SearchResult because wiki
    hits and passage hits are different shapes — the summary is only for search,
    claims come from fetching the rendered page by entity_id."""

    entity_id: str
    summary: str
    distance: float
    page_hash: str = ""
    snapshot_id: str = ""
    num_sources: int = 0
    title: str = ""


@lru_cache(maxsize=1)
def _openai() -> OpenAI:
    return OpenAI(api_key=settings.openai_api_key)


def _embed_query(text: str) -> list[float]:
    """Embed a recall query with the producer's embedding model."""
    resp = _openai().embeddings.create(
        model=settings.chroma_embedding_model, input=[text]
    )
    return resp.data[0].embedding


@lru_cache(maxsize=1)
def _get_client() -> chromadb.ClientAPI:
    return chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port)


def _get_collection(collection_name: str = COLLECTION_NAME) -> chromadb.Collection:
    # Producer writes pre-computed vectors; the consumer never lets Chroma embed.
    return _get_client().get_or_create_collection(
        name=collection_name, embedding_function=None
    )


def _query(
    collection_name: str, query: str, n_results: int
) -> tuple[list[str], list[Mapping[str, Any]], list[float]]:
    collection = _get_collection(collection_name)
    if collection.count() == 0:
        return [], [], []
    results = collection.query(
        query_embeddings=[_embed_query(query)],  # type: ignore[arg-type]
        n_results=min(n_results, collection.count()),
        include=["documents", "metadatas", "distances"],
    )
    docs = results["documents"][0] if results["documents"] else []
    metas = results["metadatas"][0] if results["metadatas"] else []
    dists = results["distances"][0] if results["distances"] else []
    return docs, metas, dists


def _result(
    doc: str, meta: Mapping[str, Any], dist: float, *, source: str
) -> SearchResult:
    return SearchResult(
        chunk=doc,
        distance=float(dist),
        content_id=str(meta.get("content_id", "")),
        title=str(meta.get("title", "")),
        author=str(meta.get("author", "")),
        url=str(meta.get("url", "")),
        content_date=str(meta.get("content_date", "")),
        source_ref=str(meta.get("source_ref", "")),
        source=source,
    )


def search(query: str, n_results: int = 5) -> list[SearchResult]:
    """Semantic search over the shared `contents` collection."""
    docs, metas, dists = _query(COLLECTION_NAME, query, n_results)
    return [
        _result(doc, meta, dist, source="content")
        for doc, meta, dist in zip(docs, metas, dists, strict=True)
    ]


def enrich_articles(
    results: list[SearchResult], *, db_path: Path | None = None
) -> list[SearchResult]:
    """Fill `url` / `author` on article hits from raw_store by content_id.

    The producer indexes content_id + title but not url/author, so display
    consumers (voice recall, frontend search) resolve them here. Mutates and
    returns the list. Hits without a raw_store row are left as-is.
    """
    for r in results:
        if r.url or not r.content_id:
            continue
        row = store.get_content_by_id(r.content_id, db_path=db_path)
        if row is not None:
            r.url = row.url or ""
            if not r.author:
                r.author = row.author or ""
    return results


def search_conversations(query: str, n_results: int = 5) -> list[SearchResult]:
    """Semantic search over session transcripts.

    The producer stores the session id inside `source_ref` (`sessions:<uuid>`),
    not a standalone metadata key — derive it here so consumers don't re-parse.
    """
    docs, metas, dists = _query(CONVERSATIONS_COLLECTION, query, n_results)
    out: list[SearchResult] = []
    for doc, meta, dist in zip(docs, metas, dists, strict=True):
        r = _result(doc, meta, dist, source="conversation")
        r.session_id = _session_id_from_source_ref(r.source_ref)
        out.append(r)
    return out


def _session_id_from_source_ref(source_ref: str) -> str | None:
    prefix = "sessions:"
    if source_ref.startswith(prefix):
        return source_ref[len(prefix) :] or None
    return None


def search_wiki(query: str, n_results: int = 3) -> list[WikiHit]:
    """Semantic search over kp's entity-wiki summaries.

    Uses get_collection (not get_or_create) so that before kp's W4 wiki-ingest
    lands there is no silent side-effect creation of an empty `wiki` collection;
    a missing collection just degrades to no wiki hits.
    """
    try:
        col = _get_client().get_collection(WIKI_COLLECTION)
    except Exception:  # InvalidCollectionException before W4 populates it
        return []
    if col.count() == 0:
        return []
    res = col.query(
        query_embeddings=[_embed_query(query)],  # type: ignore[arg-type]
        n_results=min(n_results, col.count()),
        include=["documents", "metadatas", "distances"],
    )
    docs = res["documents"][0] if res["documents"] else []
    metas = res["metadatas"][0] if res["metadatas"] else []
    dists = res["distances"][0] if res["distances"] else []
    # Join-key contract: the wiki producer (kp populate_vector_store, W4) writes
    # the entity_id into the generic `content_id` metadata key every collection
    # uses — so NA reads entity_id from `content_id`. If that contract ever
    # changes, this line and wiki_pages.fetch_entity's resolve lookup must move
    # in lockstep.
    return [
        WikiHit(
            entity_id=str(meta.get("content_id", "")),
            summary=doc,
            distance=float(dist),
            page_hash=str(meta.get("page_hash", "")),
            snapshot_id=str(meta.get("snapshot_id", "")),
            num_sources=int(meta.get("num_sources", 0) or 0),  # type: ignore[arg-type]
            title=str(meta.get("title", "")),
        )
        for doc, meta, dist in zip(docs, metas, dists, strict=True)
    ]


def search_notes(query: str, n_results: int = 5) -> list[SearchResult]:
    """Semantic search over daily notes. The clean ISO date is `content_date`."""
    docs, metas, dists = _query(NOTES_COLLECTION, query, n_results)
    return [
        _result(doc, meta, dist, source="note")
        for doc, meta, dist in zip(docs, metas, dists, strict=True)
    ]


def search_briefings(query: str, n_results: int = 5) -> list[SearchResult]:
    """Semantic search over kp's `briefings` collection (chunked brief markdown,
    a mirror of the notes lane).

    The producer carries the brief's filename in `source_ref` (`local:<file>`)
    but not the brief's status or id — so the recall consumer maps `source_ref`
    back to the on-disk BriefRow to recover title + status.
    """
    docs, metas, dists = _query(BRIEFINGS_COLLECTION, query, n_results)
    return [
        _result(doc, meta, dist, source="brief")
        for doc, meta, dist in zip(docs, metas, dists, strict=True)
    ]
