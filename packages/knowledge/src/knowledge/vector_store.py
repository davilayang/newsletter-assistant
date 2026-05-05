# src/knowledge/vector_store.py
# ChromaDB vector store — chunk, embed, and search content.

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import chromadb

from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
from core.config import settings

CHROMA_PATH: Path = settings.paths.chroma
COLLECTION_NAME = "contents"
CONVERSATIONS_COLLECTION = "conversations"
NOTES_COLLECTION = "notes"
EMBEDDING_MODEL = "all-mpnet-base-v2"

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
    source: str = "content"
    session_id: str | None = None


@lru_cache(maxsize=1)
def _get_ef() -> SentenceTransformerEmbeddingFunction:
    return SentenceTransformerEmbeddingFunction(
        model_name=EMBEDDING_MODEL, device="cpu"
    )


@lru_cache(maxsize=4)
def _get_client(chroma_path: str) -> chromadb.ClientAPI:
    Path(chroma_path).mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=chroma_path)


def _get_collection(
    collection_name: str = COLLECTION_NAME,
    chroma_path: Path = CHROMA_PATH,
) -> chromadb.Collection:
    client = _get_client(str(chroma_path))
    return client.get_or_create_collection(
        name=collection_name,
        embedding_function=_get_ef(),  # type: ignore[arg-type]  # all-mpnet-base-v2 (768-dim, runs locally on CPU)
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


def upsert_content(
    content_id: str,
    content_md: str,
    metadata: dict,
    chroma_path: Path = CHROMA_PATH,
) -> None:
    """Chunk `content_md`, embed each chunk, and upsert into ChromaDB.

    Existing chunks for `content_id` are deleted before upserting so reruns stay
    idempotent. `metadata` should contain at minimum {title, author, content_date}.
    """
    collection = _get_collection(COLLECTION_NAME, chroma_path)

    # Delete any pre-existing chunks for this content_id
    existing = collection.get(where={"content_id": content_id})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])

    chunks = _chunk_text(content_md)
    if not chunks:
        return

    ids = [f"{content_id}::chunk{i}" for i in range(len(chunks))]
    chunk_metadata = [
        {**metadata, "content_id": content_id, "chunk_index": i}
        for i in range(len(chunks))
    ]

    collection.upsert(ids=ids, documents=chunks, metadatas=chunk_metadata)  # type: ignore[arg-type]


def search(
    query: str,
    n_results: int = 5,
    chroma_path: Path = CHROMA_PATH,
) -> list[SearchResult]:
    """Semantic search over all stored content chunks."""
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

    for doc, meta, dist in zip(docs, metas, dists, strict=True):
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

    for doc, meta, dist in zip(docs, metas, dists, strict=True):
        sid = meta.get("session_id")
        output.append(
            SearchResult(
                url="",
                title=str(meta.get("started_at", "")),
                author="",
                chunk=doc,
                distance=float(dist),
                source="conversation",
                session_id=str(sid) if sid is not None else None,
            )
        )

    return output


def delete_session(session_id: str, chroma_path: Path = CHROMA_PATH) -> None:
    """Delete all chunks for a session from the conversations collection."""
    collection = _get_collection(CONVERSATIONS_COLLECTION, chroma_path)
    existing = collection.get(where={"session_id": session_id})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])


def delete_content(content_id: str, chroma_path: Path = CHROMA_PATH) -> None:
    """Delete all chunks for a content item from the contents collection."""
    collection = _get_collection(COLLECTION_NAME, chroma_path)
    existing = collection.get(where={"content_id": content_id})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])


def upsert_notes(
    notes_date: str,
    notes_md: str,
    chroma_path: Path = CHROMA_PATH,
) -> None:
    """Chunk and embed a daily notes file into the notes collection.

    Existing chunks for `notes_date` are deleted before upserting so
    re-indexing the same day replaces previous embeddings.
    `notes_date` should be an ISO date string like "2026-04-08".
    """
    collection = _get_collection(NOTES_COLLECTION, chroma_path)

    existing = collection.get(where={"notes_date": notes_date})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])

    chunks = _chunk_text(notes_md)
    if not chunks:
        return

    ids = [f"notes::{notes_date}::chunk{i}" for i in range(len(chunks))]
    chunk_metadata = [
        {"notes_date": notes_date, "chunk_index": i} for i in range(len(chunks))
    ]

    collection.upsert(ids=ids, documents=chunks, metadatas=chunk_metadata)  # type: ignore[arg-type]


def search_notes(
    query: str,
    n_results: int = 5,
    chroma_path: Path = CHROMA_PATH,
) -> list[SearchResult]:
    """Semantic search over stored notes."""
    collection = _get_collection(NOTES_COLLECTION, chroma_path)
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

    for doc, meta, dist in zip(docs, metas, dists, strict=True):
        output.append(
            SearchResult(
                url="",
                title=str(meta.get("notes_date", "")),
                author="",
                chunk=doc,
                distance=float(dist),
                source="note",
            )
        )

    return output


def delete_notes(notes_date: str, chroma_path: Path = CHROMA_PATH) -> None:
    """Delete all chunks for a date from the notes collection."""
    collection = _get_collection(NOTES_COLLECTION, chroma_path)
    existing = collection.get(where={"notes_date": notes_date})
    if existing["ids"]:
        collection.delete(ids=existing["ids"])


def rebuild_from_contents(
    contents: Iterable,
    chroma_path: Path = CHROMA_PATH,
) -> int:
    """Re-embed provided content items into ChromaDB. Returns count processed.

    Accepts any iterable of objects with content_id, content_md, title, author,
    url, and content_date attributes (e.g. store.ContentRow).
    """
    count = 0
    for item in contents:
        meta: dict = {
            "title": item.title,
            "author": item.author,
            "content_date": item.content_date.isoformat() if item.content_date else "",
        }
        if item.url:
            meta["url"] = item.url
        upsert_content(
            content_id=item.content_id,
            content_md=item.content_md,
            metadata=meta,
            chroma_path=chroma_path,
        )
        count += 1
    return count
