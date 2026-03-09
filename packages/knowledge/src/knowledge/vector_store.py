# src/knowledge/vector_store.py
# ChromaDB vector store — chunk, embed, and search article content.

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import chromadb

from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

CHROMA_PATH = Path("data/chroma")
COLLECTION_NAME = "medium_articles"
CONVERSATIONS_COLLECTION = "conversations"

# Chunking parameters (rough token estimate: 1 token ≈ 4 chars)
CHUNK_SIZE = 800  # target tokens per chunk
CHUNK_OVERLAP = 100  # overlap tokens between consecutive chunks
_CHARS_PER_TOKEN = 4


@dataclass
class SearchResult:
    url: str
    title: str
    author: str
    chunk: str
    distance: float
    source: str = "article"


def _get_collection(
    collection_name: str = COLLECTION_NAME,
    chroma_path: Path = CHROMA_PATH,
) -> chromadb.Collection:
    chroma_path.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(chroma_path))
    return client.get_or_create_collection(
        name=collection_name,
        embedding_function=DefaultEmbeddingFunction(),  # type: ignore[arg-type]  # all-MiniLM-L6-v2 (384-dim, runs locally)
        metadata={"hnsw:space": "cosine"},
    )


def _chunk_text(
    text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP
) -> list[str]:
    """Split `text` into overlapping chunks (measured in approximate tokens)."""
    chunk_chars = chunk_size * _CHARS_PER_TOKEN
    overlap_chars = overlap * _CHARS_PER_TOKEN

    if len(text) <= chunk_chars:
        return [text]

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = start + chunk_chars
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = end - overlap_chars

    return chunks


def upsert_article(
    url: str,
    raw_markdown: str,
    metadata: dict,
    chroma_path: Path = CHROMA_PATH,
) -> None:
    """Chunk `raw_markdown`, embed each chunk, and upsert into ChromaDB.

    Existing chunks for `url` are deleted before upserting so reruns stay
    idempotent. `metadata` should contain at minimum {title, author, newsletter_date}.
    """
    collection = _get_collection(COLLECTION_NAME, chroma_path)

    # Delete any pre-existing chunks for this URL
    existing = collection.get(where={"url": url})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])

    chunks = _chunk_text(raw_markdown)
    if not chunks:
        return

    ids = [f"{url}::chunk{i}" for i in range(len(chunks))]
    chunk_metadata = [
        {**metadata, "url": url, "chunk_index": i} for i in range(len(chunks))
    ]

    collection.upsert(ids=ids, documents=chunks, metadatas=chunk_metadata)  # type: ignore[arg-type]


def search(
    query: str,
    n_results: int = 5,
    chroma_path: Path = CHROMA_PATH,
) -> list[SearchResult]:
    """Semantic search over all stored article chunks."""
    collection = _get_collection(COLLECTION_NAME, chroma_path)
    if collection.count() == 0:
        return []

    results = collection.query(
        query_texts=[query],
        n_results=min(n_results, collection.count()),
        include=["documents", "metadatas", "distances"],
    )

    output: list[SearchResult] = []
    docs = results["documents"][0] if results["documents"] else []
    metas = results["metadatas"][0] if results["metadatas"] else []
    dists = results["distances"][0] if results["distances"] else []

    for doc, meta, dist in zip(docs, metas, dists):
        output.append(
            SearchResult(
                url=str(meta.get("url", "")),
                title=str(meta.get("title", "")),
                author=str(meta.get("author", "")),
                chunk=doc,
                distance=float(dist),
            )
        )

    return output


def upsert_session(
    session_id: str,
    turns_text: str,
    metadata: dict,
    chroma_path: Path = CHROMA_PATH,
) -> None:
    """Chunk and embed a session transcript into the conversations collection.

    Existing chunks for `session_id` are deleted before upserting.
    `metadata` should contain at minimum {session_id, started_at}.
    """
    collection = _get_collection(CONVERSATIONS_COLLECTION, chroma_path)

    existing = collection.get(where={"session_id": session_id})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])

    chunks = _chunk_text(turns_text)
    if not chunks:
        return

    ids = [f"{session_id}::chunk{i}" for i in range(len(chunks))]
    chunk_metadata = [
        {**metadata, "session_id": session_id, "chunk_index": i}
        for i in range(len(chunks))
    ]

    collection.upsert(ids=ids, documents=chunks, metadatas=chunk_metadata)  # type: ignore[arg-type]


def search_conversations(
    query: str,
    n_results: int = 5,
    chroma_path: Path = CHROMA_PATH,
) -> list[SearchResult]:
    """Semantic search over stored conversation transcripts."""
    collection = _get_collection(CONVERSATIONS_COLLECTION, chroma_path)
    if collection.count() == 0:
        return []

    results = collection.query(
        query_texts=[query],
        n_results=min(n_results, collection.count()),
        include=["documents", "metadatas", "distances"],
    )

    output: list[SearchResult] = []
    docs = results["documents"][0] if results["documents"] else []
    metas = results["metadatas"][0] if results["metadatas"] else []
    dists = results["distances"][0] if results["distances"] else []

    for doc, meta, dist in zip(docs, metas, dists):
        output.append(
            SearchResult(
                url="",
                title=str(meta.get("started_at", "")),
                author="",
                chunk=doc,
                distance=float(dist),
                source="conversation",
            )
        )

    return output


def delete_session(session_id: str, chroma_path: Path = CHROMA_PATH) -> None:
    """Delete all chunks for a session from the conversations collection."""
    collection = _get_collection(CONVERSATIONS_COLLECTION, chroma_path)
    existing = collection.get(where={"session_id": session_id})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])


def rebuild_from_articles(
    articles: Iterable,
    chroma_path: Path = CHROMA_PATH,
) -> int:
    """Re-embed provided articles into ChromaDB. Returns count processed.

    Accepts any iterable of objects with url, raw_markdown, title, author,
    and newsletter_date attributes (e.g. store.MediumArticleRow).
    """
    count = 0
    for article in articles:
        upsert_article(
            url=article.url,
            raw_markdown=article.raw_markdown,
            metadata={
                "title": article.title,
                "author": article.author,
                "newsletter_date": article.newsletter_date.isoformat()
                if article.newsletter_date
                else "",
            },
            chroma_path=chroma_path,
        )
        count += 1
    return count
