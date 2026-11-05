"""Search baseline harvest: per probe and depth, NA's raw corpus chunk ranking and
the corpus items MCP `search_knowledge` keeps, with title, author, url and saved
date, as JSON."""

import json
import re
import sqlite3

from pathlib import Path
from unittest.mock import patch

import pytest

from knowledge import store
from knowledge.vector_store import SearchResult

from scripts.harvest_search_baseline import harvest, prelude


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

    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", out["harvested_at"])
    assert out["depths"] == [5]
    probe = out["probes"]["7"]
    assert probe["ask"] == "agent evals"
    d5 = probe["depths"]["5"]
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
        },
        {
            "uri": "kos://piece/corpus/web::blank",
            "title": "",
            "author": None,
            "url": "https://example.com/blank",
            "date": "2026-10-02",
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


def test_prelude_round_trips_asks_exactly():
    """The asks travel as a line prepended to the script, so quotes,
    backslashes and an escaped slash must survive it unchanged."""
    asks_text = json.dumps({"3": 'a "quoted" ask with \\ and \\/ and é'})
    namespace: dict = {}
    exec(prelude(asks_text), namespace)
    assert namespace["ASKS"] == json.loads(asks_text)
