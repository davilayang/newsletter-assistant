from pathlib import Path
from unittest.mock import patch

import pytest

from knowledge import session_store, vector_store
from knowledge.vector_store import SearchResult
from mcp_server import resources, tools


def test_search_knowledge_returns_articles(raw_store_path: Path, chroma_path: Path):
    out = tools.search_knowledge(
        query="agent evaluation",
        db_path=raw_store_path,
        chroma_path=chroma_path,
    )
    assert "items" in out
    assert "cursor" in out
    assert isinstance(out["items"], list)
    if out["items"]:
        item = out["items"][0]
        assert {"uri", "score", "title", "snippet", "kind"} <= set(item)
        assert item["kind"] in {"article", "session", "note"}
        assert item["uri"].startswith(("article://", "session://", "note://"))


def test_search_knowledge_filters_sources(raw_store_path: Path, chroma_path: Path):
    out = tools.search_knowledge(
        query="agent evaluation",
        sources=["articles"],
        db_path=raw_store_path,
        chroma_path=chroma_path,
    )
    for item in out["items"]:
        assert item["kind"] == "article"


def test_search_knowledge_k_caps_at_50(raw_store_path: Path, chroma_path: Path):
    out = tools.search_knowledge(
        query="x",
        k=999,
        db_path=raw_store_path,
        chroma_path=chroma_path,
    )
    assert len(out["items"]) <= 50


def test_search_knowledge_invalid_source_raises(
    raw_store_path: Path, chroma_path: Path
):
    with pytest.raises(ValueError):
        tools.search_knowledge(
            query="x",
            sources=["bogus"],
            db_path=raw_store_path,
            chroma_path=chroma_path,
        )


def test_search_knowledge_dedupes_articles_by_url(
    raw_store_path: Path, chroma_path: Path
):
    """Vector search returns chunk-level hits; the same article URL must not
    appear twice in the results."""
    duplicate_url = "https://medium.com/@jane/why-evals"
    duplicate_hits = [
        SearchResult(
            url=duplicate_url,
            title="Why agent evals matter",
            author="Jane Doe",
            chunk="chunk one",
            distance=0.1,
        ),
        SearchResult(
            url=duplicate_url,
            title="Why agent evals matter",
            author="Jane Doe",
            chunk="chunk two",
            distance=0.2,
        ),
    ]

    with patch(
        "mcp_server.tools.vector_store.search",
        return_value=duplicate_hits,
    ):
        out = tools.search_knowledge(
            query="agent evaluation",
            sources=["articles"],
            db_path=raw_store_path,
            chroma_path=chroma_path,
        )

    uris = [item["uri"] for item in out["items"]]
    assert len(uris) == len(set(uris)), f"duplicate URIs in results: {uris}"
    # Exactly one result for the duplicated article.
    assert len(out["items"]) == 1


def test_search_knowledge_sessions_round_trip(
    raw_store_path: Path,
    chroma_path: Path,
    sessions_path: Path,
    session_id_seeded: str,
):
    """Searching ``sources=["sessions"]`` returns a ``session://transcript/{id}``
    URI that the ``session_transcript`` resource can resolve."""
    # Index the seeded session's transcript into the test chroma dir. The
    # `chroma_path` fixture only seeds article content, so we must populate
    # the conversations collection ourselves.
    sess = session_store.get_session(session_id_seeded, db_path=sessions_path)
    assert sess is not None
    turns = session_store.get_session_turns(session_id_seeded, db_path=sessions_path)
    transcript_text = "\n".join(f"{t.role}: {t.content}" for t in turns)
    vector_store.upsert_session(
        session_id=session_id_seeded,
        turns_text=transcript_text,
        metadata={
            "session_id": session_id_seeded,
            "started_at": sess.started_at.isoformat(),
        },
        chroma_path=chroma_path,
    )

    out = tools.search_knowledge(
        query="email jane acme",
        sources=["sessions"],
        db_path=raw_store_path,
        chroma_path=chroma_path,
    )

    session_hits = [item for item in out["items"] if item["kind"] == "session"]
    assert session_hits, "expected at least one session hit"
    expected_uri = f"session://transcript/{session_id_seeded}"
    assert any(item["uri"] == expected_uri for item in session_hits)

    # Round-trip: extract id from URI and resolve via session_transcript.
    uri = expected_uri
    session_id = uri.removeprefix("session://transcript/")
    resolved = resources.session_transcript(
        session_id=session_id, db_path=sessions_path
    )
    assert resolved["session_id"] == session_id_seeded
    assert resolved["turns"], "resolved session should have turns"


def test_search_knowledge_sessions_drops_missing_session_id(
    raw_store_path: Path, chroma_path: Path
):
    """Hits without a ``session_id`` (e.g. legacy entries) must be dropped so
    callers never see a dead ``session://transcript/`` URI."""
    bad_hit = SearchResult(
        url="",
        title="2026-04-29T10:00:00",
        author="",
        chunk="legacy chunk without session id",
        distance=0.1,
        source="conversation",
        session_id=None,
    )
    good_hit = SearchResult(
        url="",
        title="2026-04-29T11:00:00",
        author="",
        chunk="modern chunk with session id",
        distance=0.2,
        source="conversation",
        session_id="sess-real",
    )

    with patch(
        "mcp_server.tools.vector_store.search_conversations",
        return_value=[bad_hit, good_hit],
    ):
        out = tools.search_knowledge(
            query="anything",
            sources=["sessions"],
            db_path=raw_store_path,
            chroma_path=chroma_path,
        )

    uris = [item["uri"] for item in out["items"]]
    assert uris == ["session://transcript/sess-real"]
