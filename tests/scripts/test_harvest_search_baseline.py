"""Search baseline harvest, format v2: per probe, depth and lane, NA's raw chunk
ranking and the items its reference caller keeps, as JSON."""

import json
import re
import sqlite3

from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from knowledge import store
from knowledge.vector_store import SearchResult, WikiHit

from scripts.harvest_search_baseline import harvest, prelude


@pytest.fixture(autouse=True)
def _no_lane_hits():
    """Every lane search returns nothing unless a test says otherwise."""
    with (
        patch("knowledge.vector_store.search", return_value=[]),
        patch("knowledge.vector_store.search_conversations", return_value=[]),
        patch("knowledge.vector_store.search_notes", return_value=[]),
        patch("knowledge.vector_store.search_briefings", return_value=[]),
        patch("knowledge.vector_store.search_wiki", return_value=[]),
    ):
        yield


def _seed(db: Path, content_id: str, title: str) -> None:
    store.upsert_content_result(
        content_id=content_id,
        source_key=content_id.split("::")[0],
        content_md="body",
        scrape_status="full",
        title=title,
        author="",
        url=f"https://example.com/{title or 'blank'}",
        db_path=db,
    )
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE contents SET stored_at = '2026-10-02T08:00:00+00:00' "
            "WHERE content_id = ?",
            (content_id,),
        )


def test_harvest_records_chunks_and_resolved_items(tmp_path: Path):
    db = tmp_path / "corpus.db"
    _seed(db, "kp_queue::abc", "Stored title")
    _seed(db, "web::blank", "")
    hits = [
        SearchResult(
            chunk="full chunk text", distance=0.41, content_id="kp_queue::abc"
        ),
        SearchResult(chunk="second chunk", distance=0.42, content_id="kp_queue::abc"),
        SearchResult(chunk="gone", distance=0.5, content_id="medium::deleted"),
        SearchResult(chunk="untitled", distance=0.6, content_id="web::blank"),
    ]

    with patch("knowledge.vector_store.search", return_value=hits):
        out = harvest({"7": "agent evals"}, depths=(5,), db_path=db)

    assert out["format_version"] == 2
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", out["harvested_at"])
    assert out["depths"] == [5]
    probe = out["probes"]["7"]
    assert probe["ask"] == "agent evals"
    lanes = probe["depths"]["5"]["lanes"]
    assert set(lanes) == {"corpus", "sessions", "notes", "briefs", "wiki"}
    d5 = lanes["corpus"]
    assert d5["chunks"][0] == {
        "content_id": "kp_queue::abc",
        "distance": 0.41,
        "chunk": "full chunk text",
    }
    assert len(d5["chunks"]) == 4
    assert d5["items"] == [
        {
            "uri": "kos://piece/corpus/kp_queue::abc",
            "title": "Stored title",
            "author": None,
            "url": "https://example.com/Stored title",
            "date": "2026-10-02",
            "passages": ["full chunk text"],
        },
        {
            "uri": "kos://piece/corpus/web::blank",
            "title": "",
            "author": None,
            "url": "https://example.com/blank",
            "date": "2026-10-02",
            "passages": ["untitled"],
        },
    ]


def test_harvest_exits_when_an_item_has_no_chunk_from_the_first_search(tmp_path: Path):
    """`search_knowledge` embeds the ask again, so a near-tie at the depth
    boundary can surface an item the first search did not return."""
    db = tmp_path / "corpus.db"
    _seed(db, "kp_queue::abc", "A")
    _seed(db, "web::other", "B")
    first = [SearchResult(chunk="a", distance=0.4, content_id="kp_queue::abc")]
    second = [SearchResult(chunk="b", distance=0.4, content_id="web::other")]

    with (
        patch("knowledge.vector_store.search", side_effect=[first, second]),
        pytest.raises(SystemExit, match="probe 7, depth 5: .*web::other"),
    ):
        harvest({"7": "agent evals"}, depths=(5,), db_path=db)


def test_harvest_exits_when_mcp_drops_an_item_the_first_search_keeps(tmp_path: Path):
    """The near-tie guard runs both ways: the first search's ids, deduped and
    filtered by the lane's own drop rule, must equal MCP's, so MCP losing an
    item the first search kept also exits."""
    db = tmp_path / "corpus.db"
    _seed(db, "kp_queue::abc", "A")
    _seed(db, "web::other", "B")
    first = [
        SearchResult(chunk="a", distance=0.4, content_id="kp_queue::abc"),
        SearchResult(chunk="b", distance=0.5, content_id="web::other"),
    ]
    second = [SearchResult(chunk="a", distance=0.4, content_id="kp_queue::abc")]

    with (
        patch("knowledge.vector_store.search", side_effect=[first, second]),
        pytest.raises(SystemExit, match="probe 7, depth 5: .*web::other"),
    ):
        harvest({"7": "agent evals"}, depths=(5,), db_path=db)


def test_harvest_keeps_mcp_order_when_only_the_order_differs(tmp_path: Path):
    """The near-tie guard compares membership, not order: a tied pair swapping
    places between the two embeddings is kept, in MCP's order, since the port
    check tolerates tie swaps."""
    db = tmp_path / "corpus.db"
    _seed(db, "kp_queue::abc", "A")
    _seed(db, "web::other", "B")
    first = [
        SearchResult(chunk="a", distance=0.4, content_id="kp_queue::abc"),
        SearchResult(chunk="b", distance=0.40001, content_id="web::other"),
    ]
    second = [
        SearchResult(chunk="b", distance=0.4, content_id="web::other"),
        SearchResult(chunk="a", distance=0.40001, content_id="kp_queue::abc"),
    ]

    with patch("knowledge.vector_store.search", side_effect=[first, second]):
        out = harvest({"7": "agent evals"}, depths=(5,), db_path=db)

    uris = [i["uri"] for i in _lane(out, "corpus")["items"]]
    assert uris == ["kos://piece/corpus/web::other", "kos://piece/corpus/kp_queue::abc"]


def test_harvest_exits_when_a_resolved_wiki_page_file_is_missing(tmp_path: Path):
    """A hit whose entity resolve.json still points at a file that is not on
    disk means a partial copy of kp's wiki; dropping it would understate the
    reference, so it exits."""
    hits = [WikiHit(entity_id="e1", summary="s", distance=0.2)]
    resolve = {"schema_version": 1, "entities": {"e1": {"file": "pages/e1.md"}}}
    with (
        patch("knowledge.vector_store.search_wiki", return_value=hits),
        patch("knowledge.wiki_pages._load_resolve", return_value=resolve),
        patch("knowledge.wiki_pages._wiki_dir", return_value=tmp_path),
        patch("knowledge.wiki_pages.fetch_entity", return_value=None),
        pytest.raises(SystemExit, match="probe 7, depth 5: .*e1"),
    ):
        harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")


def test_harvest_exits_when_wiki_hits_exist_but_resolve_json_is_unreadable(
    tmp_path: Path,
):
    """A missing or unreadable resolve.json would drop every wiki hit and leave
    an empty reference that any searcher matches; it exits instead."""
    hits = [WikiHit(entity_id="e1", summary="s", distance=0.2)]
    with (
        patch("knowledge.vector_store.search_wiki", return_value=hits),
        patch("knowledge.wiki_pages._load_resolve", return_value=None),
        pytest.raises(SystemExit, match="probe 7, depth 5: .*resolve.json"),
    ):
        harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")


def test_harvest_exits_when_brief_hits_exist_but_no_brief_reads_back(
    tmp_path: Path,
):
    """An empty or unreadable briefs directory would drop every brief hit and
    leave an empty reference; it exits instead."""
    hits = [SearchResult(chunk="a", distance=0.3, source_ref="local:a.md")]
    with (
        patch("knowledge.vector_store.search_briefings", return_value=hits),
        patch("core.briefs.list_briefs", return_value=[]),
        pytest.raises(SystemExit, match="probe 7, depth 5: .*briefs"),
    ):
        harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")


def test_prelude_round_trips_asks_exactly():
    """The asks travel as a line prepended to the script, so quotes,
    backslashes and an escaped slash must survive it unchanged."""
    asks_text = json.dumps({"3": 'a "quoted" ask with \\ and \\/ and é'})
    namespace: dict = {}
    exec(prelude(asks_text), namespace)
    assert namespace["ASKS"] == json.loads(asks_text)


def _lane(out: dict, lane: str) -> dict:
    return out["probes"]["7"]["depths"]["5"]["lanes"][lane]


def test_sessions_lane_keeps_one_item_per_stored_session(tmp_path: Path):
    """MCP's sessions lane: one item per session at its best-ranked chunk, and a
    session no longer in sessions.db dropped."""
    hits = [
        SearchResult(chunk="best", distance=0.3, session_id="s1"),
        SearchResult(chunk="gone", distance=0.4, session_id="s2"),
        SearchResult(chunk="later", distance=0.5, session_id="s1"),
    ]
    stored = {
        "s1": SimpleNamespace(
            started_at=datetime(2026, 10, 2, 9, tzinfo=UTC), summary="Talked RAG"
        )
    }

    with (
        patch("knowledge.vector_store.search_conversations", return_value=hits),
        patch("knowledge.session_store.get_session", side_effect=stored.get),
    ):
        out = harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")

    lane = _lane(out, "sessions")
    assert lane["chunks"][1] == {"session_id": "s2", "distance": 0.4, "chunk": "gone"}
    assert len(lane["chunks"]) == 3
    assert lane["items"] == [
        {
            "uri": "kos://piece/session/s1",
            "date": "2026-10-02",
            "summary": "Talked RAG",
            "passages": ["best"],
        }
    ]


def test_notes_lane_keeps_one_item_per_readable_note(tmp_path: Path):
    """MCP's notes lane: the note id is the file stem, one item per note at its
    best-ranked chunk, and a note that does not read back dropped."""
    stem = "2026-10-02_rag-notes-abc123"
    hits = [
        SearchResult(
            chunk="best", distance=0.3, source_ref=f"local:{stem}.md", title="RAG notes"
        ),
        SearchResult(
            chunk="stray", distance=0.4, source_ref="local:README.md", title="README"
        ),
        SearchResult(
            chunk="later",
            distance=0.5,
            source_ref=f"local:{stem}.md",
            title="RAG notes",
        ),
    ]
    readable = {stem: SimpleNamespace(date=date(2026, 10, 2))}

    with (
        patch("knowledge.vector_store.search_notes", return_value=hits),
        patch("core.notes.read_note", side_effect=readable.get),
    ):
        out = harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")

    lane = _lane(out, "notes")
    assert lane["chunks"][1] == {
        "source_ref": "local:README.md",
        "distance": 0.4,
        "chunk": "stray",
    }
    assert len(lane["chunks"]) == 3
    assert lane["items"] == [
        {
            "uri": f"kos://piece/note/{stem}",
            "title": "RAG notes",
            "date": "2026-10-02",
            "passages": ["best"],
        }
    ]


def _brief(brief_id: str, name: str, title: str, status: str) -> SimpleNamespace:
    return SimpleNamespace(
        brief_id=brief_id,
        title=title,
        status=status,
        drafted_at=datetime(2026, 10, 3, 12, tzinfo=UTC),
        path=Path("/briefs") / name,
    )


def test_briefs_lane_follows_voice_resolve_by_filename(tmp_path: Path):
    """Voice's briefs lane: each hit's file name maps to its brief, one item
    per brief in rank order, and a hit whose file is not on disk dropped."""
    hits = [
        SearchResult(chunk="a1", distance=0.3, source_ref="local:a.md"),
        SearchResult(chunk="x", distance=0.35, source_ref="local:deleted.md"),
        SearchResult(chunk="a2", distance=0.4, source_ref="local:a.md"),
        SearchResult(chunk="b", distance=0.5, source_ref="local:b.md"),
    ]
    rows = [
        _brief("0190-b", "b.md", "Second question", "done"),
        _brief("0190-a", "a.md", "First question", "open"),
    ]

    with (
        patch("knowledge.vector_store.search_briefings", return_value=hits),
        patch("core.briefs.list_briefs", return_value=rows),
    ):
        out = harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")

    lane = _lane(out, "briefs")
    assert lane["chunks"][0] == {
        "source_ref": "local:a.md",
        "brief_id": "0190-a",
        "distance": 0.3,
        "chunk": "a1",
    }
    assert lane["chunks"][1] == {
        "source_ref": "local:deleted.md",
        "brief_id": None,
        "distance": 0.35,
        "chunk": "x",
    }
    assert len(lane["chunks"]) == 4
    assert lane["items"] == [
        {
            "uri": "kos://piece/brief/0190-a",
            "title": "First question",
            "date": "2026-10-03",
            "meta": {"status": "open"},
        },
        {
            "uri": "kos://piece/brief/0190-b",
            "title": "Second question",
            "date": "2026-10-03",
            "meta": {"status": "done"},
        },
    ]


def test_wiki_lane_follows_voice_resolve_drop_and_stale(tmp_path: Path):
    """Voice's wiki lane: each hit resolves to its page (with the hit's
    page_hash, so a re-rendered page comes back stale), a pruned page is
    dropped, and related is cut to the four the contract allows."""
    hits = [
        WikiHit(entity_id="e1", summary="RAG is…", distance=0.2, page_hash="old"),
        WikiHit(entity_id="pruned", summary="gone", distance=0.3, page_hash="h"),
    ]
    page = SimpleNamespace(
        title="RAG",
        summary="RAG is retrieval then generation.",
        num_sources=3,
        stale=True,
        related=["A", "B", "C", "D", "E"],
        has_derived=True,
    )

    def fetch(entity_id: str, expected_page_hash: str | None = None):
        return page if (entity_id, expected_page_hash) == ("e1", "old") else None

    with (
        patch("knowledge.vector_store.search_wiki", return_value=hits),
        patch(
            "knowledge.wiki_pages._load_resolve",
            return_value={"schema_version": 1, "entities": {"e1": {}}},
        ),
        patch("knowledge.wiki_pages.fetch_entity", side_effect=fetch),
    ):
        out = harvest({"7": "rag"}, depths=(5,), db_path=tmp_path / "corpus.db")

    lane = _lane(out, "wiki")
    assert lane["chunks"] == [
        {"entity_id": "e1", "distance": 0.2, "chunk": "RAG is…"},
        {"entity_id": "pruned", "distance": 0.3, "chunk": "gone"},
    ]
    assert lane["items"] == [
        {
            "uri": "kos://piece/wiki/e1",
            "title": "RAG",
            "summary": "RAG is retrieval then generation.",
            "meta": {
                "num_sources": 3,
                "stale": True,
                "related": ["A", "B", "C", "D"],
                "has_user_notes": True,
            },
        }
    ]
