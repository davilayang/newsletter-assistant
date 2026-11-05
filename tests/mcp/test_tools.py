from pathlib import Path
from unittest.mock import patch

import chromadb
import pytest

from knowledge import session_store
from knowledge.vector_store import SearchResult, WikiHit
from mcp_server import resources, tools

from .conftest import seed_chunk


def test_search_knowledge_returns_corpus_items(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    out = tools.search_knowledge(query="agent evaluation", db_path=corpus_path)
    assert "items" in out
    assert "cursor" in out
    assert isinstance(out["items"], list)
    if out["items"]:
        item = out["items"][0]
        assert {"uri", "score", "title", "snippet", "kind"} <= set(item)
        assert item["kind"] in {"corpus", "session", "note"}
        assert item["uri"].startswith(f"kos://piece/{item['kind']}/")


def test_search_knowledge_filters_sources(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    out = tools.search_knowledge(
        query="agent evaluation",
        sources=["corpus"],
        db_path=corpus_path,
    )
    for item in out["items"]:
        assert item["kind"] == "corpus"


def test_search_knowledge_k_caps_at_50(corpus_path: Path, chroma: chromadb.ClientAPI):
    out = tools.search_knowledge(query="x", k=999, db_path=corpus_path)
    assert len(out["items"]) <= 50


def test_search_knowledge_invalid_source_raises(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    with pytest.raises(ValueError):
        tools.search_knowledge(query="x", sources=["bogus"], db_path=corpus_path)


def test_search_knowledge_dedupes_corpus_items_by_content_id(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    """Vector search returns chunk-level hits; the same content_id must
    not appear twice in the results."""
    duplicate_id = "medium::aaa"
    duplicate_hits = [
        SearchResult(
            content_id=duplicate_id,
            title="Why agent evals matter",
            chunk="chunk one",
            distance=0.1,
        ),
        SearchResult(
            content_id=duplicate_id,
            title="Why agent evals matter",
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
            sources=["corpus"],
            db_path=corpus_path,
        )

    uris = [item["uri"] for item in out["items"]]
    assert len(uris) == len(set(uris)), f"duplicate URIs in results: {uris}"
    # Exactly one result for the duplicated corpus item.
    assert len(out["items"]) == 1


def test_search_knowledge_sessions_round_trip(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    sessions_path: Path,
    session_id_seeded: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """Searching ``sources=["sessions"]`` returns a ``kos://piece/session/{id}``
    URI that the ``session_transcript`` resource can resolve."""
    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)
    # The producer stores the session id inside source_ref ("sessions:<id>");
    # seed the conversations collection producer-shape (the `chroma` fixture
    # only seeds corpus items).
    sess = session_store.get_session(session_id_seeded, db_path=sessions_path)
    assert sess is not None
    turns = session_store.get_session_turns(session_id_seeded, db_path=sessions_path)
    transcript_text = "\n".join(f"{t.role}: {t.content}" for t in turns)
    seed_chunk(
        chroma,
        "conversations",
        doc_id=session_id_seeded,
        text=transcript_text,
        metadata={
            "title": "a session about email",
            "source_ref": f"sessions:{session_id_seeded}",
            "started_at": sess.started_at.isoformat(),
        },
    )

    out = tools.search_knowledge(
        query="email jane acme",
        sources=["sessions"],
        db_path=corpus_path,
    )

    session_hits = [item for item in out["items"] if item["kind"] == "session"]
    assert session_hits, "expected at least one session hit"
    expected_uri = f"kos://piece/session/{session_id_seeded}"
    assert any(item["uri"] == expected_uri for item in session_hits)

    # Round-trip: extract id from URI and resolve via session_transcript.
    uri = expected_uri
    session_id = uri.removeprefix("kos://piece/session/")
    resolved = resources.session_transcript(
        session_id=session_id, db_path=sessions_path
    )
    assert resolved["session_id"] == session_id_seeded
    assert resolved["turns"], "resolved session should have turns"


def test_search_knowledge_sessions_drops_missing_session_id(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    sessions_path: Path,
    session_id_seeded: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """Hits whose ``source_ref`` yields no ``session_id`` must be dropped so
    callers never see a dead session URI."""
    bad_hit = SearchResult(
        title="2026-04-29T10:00:00",
        chunk="chunk whose source_ref carries no session id",
        distance=0.1,
        source="conversation",
        session_id=None,
    )
    good_hit = SearchResult(
        title="2026-04-29T11:00:00",
        chunk="modern chunk with session id",
        distance=0.2,
        source="conversation",
        session_id=session_id_seeded,
    )

    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)
    with patch(
        "mcp_server.tools.vector_store.search_conversations",
        return_value=[bad_hit, good_hit],
    ):
        out = tools.search_knowledge(
            query="anything",
            sources=["sessions"],
            db_path=corpus_path,
        )

    uris = [item["uri"] for item in out["items"]]
    assert uris == [f"kos://piece/session/{session_id_seeded}"]


def test_search_knowledge_wiki_lane_returns_wiki_uris(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    """`sources=["wiki"]` fans out to `search_wiki` and yields
    `kos://piece/wiki/{entity_id}` URIs the `wiki_resource` handler can resolve."""
    hits = [
        WikiHit(
            entity_id="e_ah",
            summary="Agent harness is an end-to-end fixture at the fetcher boundary.",
            distance=0.15,
            title="Agent harness",
            num_sources=3,
        ),
        WikiHit(
            entity_id="e_kimi",
            summary="Kimi K2.5 is an open-source LLM with 256K context.",
            distance=0.22,
            title="Kimi K2.5",
            num_sources=5,
        ),
    ]
    with patch(
        "mcp_server.tools.vector_store.search_wiki",
        return_value=hits,
    ):
        out = tools.search_knowledge(
            query="agent harness",
            sources=["wiki"],
            db_path=corpus_path,
        )
    uris = [item["uri"] for item in out["items"]]
    assert "kos://piece/wiki/e_ah" in uris
    assert "kos://piece/wiki/e_kimi" in uris
    kinds = {item["kind"] for item in out["items"]}
    assert kinds == {"wiki"}
    # Snippet carries the summary — the vetted retrieval hook.
    ah = next(item for item in out["items"] if item["uri"] == "kos://piece/wiki/e_ah")
    assert "end-to-end fixture" in ah["snippet"]
    assert ah["title"] == "Agent harness"


def test_search_knowledge_notes_one_item_per_resolvable_note(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Chunks of one note collapse to one item keyed by the file stem; a hit
    that names no readable note file (missing ref, a file outside the per-note
    naming, a deleted note) is dropped rather than emitted as a dead URI."""
    from core import notes

    monkeypatch.setattr(notes, "NOTES_DIR", tmp_path)
    stem = notes.save_note("body", "Evals", "https://x/e").stem
    hits = [
        SearchResult(chunk="a", distance=0.1, source_ref=f"local:{stem}.md"),
        SearchResult(chunk="b", distance=0.2, source_ref=f"local:{stem}.md"),
        SearchResult(chunk="c", distance=0.3, source_ref=""),
        SearchResult(
            chunk="d", distance=0.4, source_ref="local:2026-10-19_waterfall.md"
        ),
        SearchResult(
            chunk="e", distance=0.5, source_ref="local:2026-11-03_gone-abcdef.md"
        ),
    ]
    with patch("mcp_server.tools.vector_store.search_notes", return_value=hits):
        out = tools.search_knowledge(query="x", sources=["notes"], db_path=corpus_path)

    assert [item["uri"] for item in out["items"]] == [f"kos://piece/note/{stem}"]


def test_search_knowledge_sessions_drops_a_session_no_longer_stored(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    sessions_path: Path,
    session_id_seeded: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """The index can outlive a session (sessions.db is prunable); a hit for a
    session that is gone would hand out a URI that cannot open, so it is dropped."""
    monkeypatch.setattr(session_store, "DB_PATH", sessions_path)
    hits = [
        SearchResult(
            chunk="a", distance=0.1, source="conversation", session_id="sess-pruned"
        ),
        SearchResult(
            chunk="b", distance=0.2, source="conversation", session_id=session_id_seeded
        ),
    ]
    with patch("mcp_server.tools.vector_store.search_conversations", return_value=hits):
        out = tools.search_knowledge(
            query="x", sources=["sessions"], db_path=corpus_path
        )

    assert [item["uri"] for item in out["items"]] == [
        f"kos://piece/session/{session_id_seeded}"
    ]


def test_search_knowledge_sessions_drops_a_session_whose_row_does_not_parse(
    corpus_path: Path, chroma: chromadb.ClientAPI, monkeypatch: pytest.MonkeyPatch
):
    """A stored session whose row cannot be read cannot be opened either; it is
    dropped instead of failing the whole search."""

    def _get(session_id, db_path=None):
        if session_id == "sess-bad":
            raise ValueError("Invalid isoformat string")
        return object()

    monkeypatch.setattr(session_store, "get_session", _get)
    hits = [
        SearchResult(
            chunk="a", distance=0.1, source="conversation", session_id="sess-bad"
        ),
        SearchResult(
            chunk="b", distance=0.2, source="conversation", session_id="sess-ok"
        ),
    ]
    with patch("mcp_server.tools.vector_store.search_conversations", return_value=hits):
        out = tools.search_knowledge(
            query="x", sources=["sessions"], db_path=corpus_path
        )

    assert [item["uri"] for item in out["items"]] == ["kos://piece/session/sess-ok"]
