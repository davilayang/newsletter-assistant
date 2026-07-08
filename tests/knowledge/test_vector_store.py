# tests/knowledge/test_vector_store.py
#
# NA is a read-only consumer of the shared knowledge-pipeline Chroma. These
# tests stub the two seams — the HttpClient (-> in-memory EphemeralClient) and
# the OpenAI query embedder (-> deterministic bag-of-words) — and seed each
# collection with PRE-COMPUTED embeddings, exactly as the producer writes them
# (embedding_function=None). No network, no OpenAI, no local persistence.

import chromadb
import pytest

from chromadb.config import Settings
from knowledge import vector_store

# Deterministic stand-in for the OpenAI query embedder. A doc and a query that
# share vocabulary land near each other under cosine distance.
_VOCAB = ["retrieval", "generation", "vector", "database", "session", "research"]


def _fake_embed(text: str) -> list[float]:
    t = text.lower()
    v = [float(t.count(w)) for w in _VOCAB]
    return v if any(v) else [1.0] + [0.0] * (len(_VOCAB) - 1)


@pytest.fixture()
def store(monkeypatch: pytest.MonkeyPatch) -> chromadb.ClientAPI:
    """In-memory Chroma standing in for the shared producer store.

    EphemeralClient is process-shared, so reset() to isolate each test.
    """
    client = chromadb.EphemeralClient(settings=Settings(allow_reset=True))
    client.reset()
    monkeypatch.setattr(vector_store, "_get_client", lambda: client)
    monkeypatch.setattr(vector_store, "_embed_query", _fake_embed)
    return client


def _seed(
    client: chromadb.ClientAPI,
    collection: str,
    *,
    doc_id: str,
    text: str,
    metadata: dict,
) -> None:
    """Mimic a producer write: pre-computed embedding, embedding_function=None."""
    col = client.get_or_create_collection(collection, embedding_function=None)
    col.upsert(
        ids=[f"{doc_id}::chunk0"],
        embeddings=[_fake_embed(text)],
        documents=[text],
        metadatas=[{**metadata, "content_id": doc_id, "chunk_index": 0}],
    )


# ── article enrichment (producer omits url/author) ────────────────────────────


def test_enrich_articles_fills_url_author_from_raw_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    row = SimpleNamespace(url="https://medium.com/x", author="Jane Doe")
    monkeypatch.setattr(
        vector_store.store,
        "get_content_by_id",
        lambda cid, db_path=None: row if cid == "c1" else None,
    )
    results = [
        vector_store.SearchResult(chunk="body", distance=0.1, content_id="c1"),
        vector_store.SearchResult(chunk="body", distance=0.2, content_id="missing"),
    ]

    vector_store.enrich_articles(results)

    assert results[0].url == "https://medium.com/x"
    assert results[0].author == "Jane Doe"
    # No raw_store row -> left untouched (empty), never errors.
    assert results[1].url == ""


# ── contents ────────────────────────────────────────────────────────────────


def test_search_returns_nearest_with_content_id_and_source_ref(
    store: chromadb.ClientAPI,
) -> None:
    _seed(
        store,
        "contents",
        doc_id="medium::https://medium.com/rag",
        text="Retrieval augmented generation grounds LLM answers.",
        metadata={
            "title": "RAG Pipelines",
            "source_ref": "raw_store:medium::https://medium.com/rag",
            "content_date": "2026-02-28",
        },
    )
    _seed(
        store,
        "contents",
        doc_id="medium::https://medium.com/db",
        text="A vector database stores embeddings.",
        metadata={"title": "Vector DBs", "source_ref": "raw_store:db"},
    )

    results = vector_store.search("retrieval augmented generation", n_results=2)

    assert results
    top = results[0]
    assert top.content_id == "medium::https://medium.com/rag"
    assert top.title == "RAG Pipelines"
    assert top.source_ref == "raw_store:medium::https://medium.com/rag"
    assert isinstance(top.distance, float)


def test_search_empty_collection_returns_empty(store: chromadb.ClientAPI) -> None:
    assert vector_store.search("anything") == []


# ── conversations ─────────────────────────────────────────────────────────────


def test_search_conversations_derives_session_id_from_source_ref(
    store: chromadb.ClientAPI,
) -> None:
    sid = "d803cab8-088f-4536-80e8-4b2ad22699f6"
    _seed(
        store,
        "conversations",
        doc_id="conv-chunk",
        text="We discussed retrieval and the session went deep.",
        metadata={
            "title": "a session about retrieval",
            "source_ref": f"sessions:{sid}",
            "started_at": "2026-03-09T22:19:03+00:00",
        },
    )

    results = vector_store.search_conversations("retrieval session", n_results=1)

    assert results
    assert results[0].session_id == sid
    assert results[0].source == "conversation"
    assert results[0].source_ref == f"sessions:{sid}"


# ── notes ─────────────────────────────────────────────────────────────────────


def test_search_notes_carries_content_date(store: chromadb.ClientAPI) -> None:
    _seed(
        store,
        "notes",
        doc_id="720b677af5706d2e",
        text="Notes about a vector database I read today.",
        metadata={
            "title": "2026 03 10 notes",
            "content_date": "2026-03-10",
            "source_ref": "local:2026-03-10_notes.md",
        },
    )

    results = vector_store.search_notes("vector database", n_results=1)

    assert results
    assert results[0].source == "note"
    assert results[0].content_date == "2026-03-10"


# ── wiki ──────────────────────────────────────────────────────────────────────


def test_search_wiki_carries_entity_id_and_page_hash(
    store: chromadb.ClientAPI,
) -> None:
    _seed(
        store,
        "wiki",
        doc_id="e_abc",
        text="Retrieval augmented generation grounds LLM answers in sources.",
        metadata={
            "title": "Retrieval Augmented Generation",
            "num_sources": 2,
            "page_hash": "h1",
            "snapshot_id": "s1",
        },
    )

    hits = vector_store.search_wiki("retrieval augmented generation", n_results=1)

    assert hits
    top = hits[0]
    assert top.entity_id == "e_abc"
    assert top.num_sources == 2
    assert top.page_hash == "h1"
    assert top.snapshot_id == "s1"
    assert top.title == "Retrieval Augmented Generation"
    assert isinstance(top.distance, float)


def test_search_wiki_missing_collection_returns_empty(
    store: chromadb.ClientAPI,
) -> None:
    # Pre-W4: no `wiki` collection exists. search_wiki must return [] AND must
    # NOT create the collection as a side-effect (get_collection, not
    # get_or_create).
    assert vector_store.search_wiki("anything") == []
    existing = {c.name for c in store.list_collections()}
    assert "wiki" not in existing


def test_search_briefings_carries_source_ref(store: chromadb.ClientAPI) -> None:
    # kp's briefings collection carries the brief's filename in source_ref
    # (`local:<file>`); NA maps that back to the BriefRow for title + status.
    _seed(
        store,
        "briefings",
        doc_id="hash16",
        text="retrieval vector database session research generation",
        metadata={
            "title": "Profile card growth",
            "source_ref": "local:2026-06-20_profile-card-019ee659.md",
        },
    )

    hits = vector_store.search_briefings("retrieval vector research", n_results=1)

    assert hits
    assert hits[0].source == "brief"
    assert hits[0].source_ref == "local:2026-06-20_profile-card-019ee659.md"
