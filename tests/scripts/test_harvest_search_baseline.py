"""Search baseline harvest: what NA's corpus lane shows, in the shared harvest format."""

from pathlib import Path
from unittest.mock import patch

from knowledge import store
from knowledge.vector_store import SearchResult

from scripts.harvest_search_baseline import harvest


def test_harvest_records_chunks_and_resolved_items(tmp_path: Path):
    db = tmp_path / "corpus.db"
    store.upsert_content_result(
        content_id="kp_queue::abc",
        source_key="kp_queue",
        content_md="body",
        scrape_status="full",
        title="Stored title",
        author="",
        url="https://example.com/a",
        db_path=db,
    )
    hits = [
        SearchResult(
            chunk="full chunk text", distance=0.41, content_id="kp_queue::abc"
        ),
        SearchResult(chunk="second chunk", distance=0.42, content_id="kp_queue::abc"),
        SearchResult(chunk="gone", distance=0.5, content_id="medium::deleted"),
    ]

    with patch("knowledge.vector_store.search", return_value=hits):
        out = harvest({"7": "agent evals"}, depths=(5,), db_path=db)

    assert out["depths"] == [5]
    probe = out["probes"]["7"]
    assert probe["ask"] == "agent evals"
    d5 = probe["depths"]["5"]
    assert d5["chunks"][0] == {
        "content_id": "kp_queue::abc",
        "distance": 0.41,
        "chunk": "full chunk text",
    }
    assert len(d5["chunks"]) == 3
    assert d5["items"] == [
        {
            "uri": "kos://piece/corpus/kp_queue::abc",
            "title": "Stored title",
            "author": None,
            "url": "https://example.com/a",
            "date": store.get_content_by_id("kp_queue::abc", db_path=db)
            .stored_at.date()
            .isoformat(),
        }
    ]
