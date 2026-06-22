"""Shared fixtures for MCP tests — seed temp SQLite + an in-memory Chroma.

NA reads a shared producer Chroma (HttpClient, embedding_function=None, vectors
pre-computed with OpenAI). Tests stub the two seams — the client (-> in-memory
EphemeralClient) and the query embedder (-> deterministic token-hash) — and seed
each collection with pre-computed embeddings, exactly as the producer writes.
"""

import hashlib

from datetime import date
from pathlib import Path
from typing import Any

import chromadb
import pytest

from chromadb.config import Settings
from core import briefs as _briefs
from knowledge import session_store, store, vector_store

_EMBED_DIM = 64


def fake_embed(text: str) -> list[float]:
    """Deterministic bag-of-words-by-token-hash. Shared words -> near vectors."""
    v = [0.0] * _EMBED_DIM
    for word in text.lower().split():
        h = int(hashlib.md5(word.encode()).hexdigest(), 16) % _EMBED_DIM
        v[h] += 1.0
    return v if any(v) else [1.0] + [0.0] * (_EMBED_DIM - 1)


def seed_chunk(
    client: chromadb.ClientAPI,
    collection: str,
    *,
    doc_id: str,
    text: str,
    metadata: dict[str, Any],
) -> None:
    """Mimic a producer write: pre-computed embedding, embedding_function=None."""
    col = client.get_or_create_collection(collection, embedding_function=None)
    col.upsert(
        ids=[f"{doc_id}::chunk0"],
        embeddings=[fake_embed(text)],
        documents=[text],
        metadatas=[{**metadata, "content_id": doc_id, "chunk_index": 0}],
    )


def seed_brief(briefs_dir: Path, **overrides: Any) -> _briefs.BriefRow:
    """Shared brief-seeding helper for MCP tests.

    ``overrides`` patch any of save_brief's kwargs. Defaults keep tests
    terse — only the fields under test need to be passed explicitly.
    """
    payload: dict[str, Any] = dict(
        title="Test brief",
        question="How does X work?",
        body="# Test\nBody.",
        content_ids=["c1"],
        briefs_dir=briefs_dir,
    )
    payload.update(overrides)
    return _briefs.save_brief(**payload)


@pytest.fixture
def raw_store_path(tmp_path: Path) -> Path:
    """Initialised raw_store.db with two seed articles (medium + the_batch)."""
    db_path = tmp_path / "raw_store.db"
    today = date.today()

    store.upsert_content_result(
        content_id="medium::aaa",
        source_key="medium",
        content_md=(
            "## Body\n"
            + (
                "Agent evaluation is critical because production traffic surfaces "
                "edge cases. "
            )
            * 50
        ),
        scrape_status="full",
        fetch_tier="jina",
        fetch_attempts=1,
        title="Why agent evals matter",
        author="Jane Doe",
        url="https://medium.com/@jane/why-evals",
        content_date=today,
        content_origin="newsletter",
        db_path=db_path,
    )
    store.upsert_content_result(
        content_id="the_batch::bbb",
        source_key="the_batch",
        content_md="Roundup of the week's AI papers and industry news. " * 30,
        scrape_status="full",
        fetch_tier=None,
        fetch_attempts=1,
        title="Weekly AI roundup",
        author="DeepLearning.AI",
        url="https://thebatch.example/issue-42",
        content_date=today,
        content_origin="newsletter",
        db_path=db_path,
    )
    return db_path


@pytest.fixture
def session_id_seeded() -> str:
    return "sess-2026-04-29-test"


@pytest.fixture
def sessions_path(tmp_path: Path, session_id_seeded: str) -> Path:
    """Initialised sessions.db with one seed transcript including PII."""
    db_path = tmp_path / "sessions.db"
    session_store.create_session(
        session_id=session_id_seeded,
        prompt_n_docstrings_hash="hash",
        model_config_hash="hash",
        db_path=db_path,
    )
    session_store.append_turn(
        session_id_seeded,
        "user",
        "Email me at jane@acme.org.",
        db_path=db_path,
    )
    session_store.append_turn(
        session_id_seeded,
        "assistant",
        "Sure — I'll send to jane@acme.org shortly.",
        db_path=db_path,
    )
    session_store.end_session(
        session_id_seeded, summary="Test summary.", db_path=db_path
    )
    return db_path


@pytest.fixture
def chroma(monkeypatch: pytest.MonkeyPatch, raw_store_path: Path) -> chromadb.ClientAPI:
    """In-memory Chroma seeded with the two articles, producer-shape.

    Monkeypatches the vector_store seams so all reads hit this client. Producer
    metadata carries content_id + source_ref (no url/author). Returns the client
    so tests can seed extra collections (conversations/notes/research).
    """
    client = chromadb.EphemeralClient(settings=Settings(allow_reset=True))
    client.reset()
    monkeypatch.setattr(vector_store, "_get_client", lambda: client)
    monkeypatch.setattr(vector_store, "_embed_query", fake_embed)

    for content_id in ("medium::aaa", "the_batch::bbb"):
        row = store.get_content_by_id(content_id, db_path=raw_store_path)
        assert row is not None
        seed_chunk(
            client,
            "contents",
            doc_id=content_id,
            text=row.content_md,
            metadata={
                "title": row.title,
                "source_ref": f"raw_store:{content_id}",
                "content_date": row.content_date.isoformat()
                if row.content_date
                else "",
            },
        )
    return client
