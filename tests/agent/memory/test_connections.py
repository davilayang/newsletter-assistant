# tests/agent/memory/test_connections.py

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch


def _hit(
    title: str,
    chunk: str,
    distance: float,
    source: str = "article",
    url: str | None = None,
):
    """Build a mock retrieval hit with the attributes find_connections reads."""
    h = MagicMock()
    h.title = title
    h.chunk = chunk
    h.distance = distance
    h.source = source
    h.url = url
    h.author = None
    return h


def test_find_connections_returns_results() -> None:
    from agent.memory.connections import ConnectionResult, find_connections

    article_hits = [_hit("RAG chunking", "Slot per table parallelism", 0.2)]
    # Use today's date so the recency filter doesn't drop it
    today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
    note_hits = [_hit(today, "dbt redesign notes", 0.3, source="note")]

    with patch("agent.memory.connections.vector_store") as mock_vs:
        mock_vs.search.return_value = article_hits
        mock_vs.search_notes.return_value = note_hits
        results = find_connections(
            "test_content_id",
            k=5,
            recency_days=90,
            content_text="RAG chunking patterns",
        )

    assert all(isinstance(r, ConnectionResult) for r in results)
    assert len(results) <= 5
    # Both hits should make it through (sorted by distance)
    assert {r.title for r in results} >= {"RAG chunking", today}


def test_find_connections_recency_filters_old_notes() -> None:
    """Notes older than recency_days are dropped (note titles are date strings)."""
    from agent.memory.connections import find_connections

    old_date = (datetime.now(tz=timezone.utc) - timedelta(days=180)).strftime(
        "%Y-%m-%d"
    )
    article_hits = []
    note_hits = [_hit(old_date, "old note", 0.1, source="note")]

    with patch("agent.memory.connections.vector_store") as mock_vs:
        mock_vs.search.return_value = article_hits
        mock_vs.search_notes.return_value = note_hits
        results = find_connections(
            "test_content_id",
            k=5,
            recency_days=90,
            content_text="anything",
        )
    assert results == []


def test_find_connections_skips_self() -> None:
    """A hit whose URL matches content_id is dropped (don't recommend the article being read)."""
    from agent.memory.connections import find_connections

    self_hit = _hit("Same article", "self body", 0.1, source="article", url="self_url")
    other_hit = _hit("Other", "other body", 0.5, source="article", url="other_url")
    with patch("agent.memory.connections.vector_store") as mock_vs:
        mock_vs.search.return_value = [self_hit, other_hit]
        mock_vs.search_notes.return_value = []
        results = find_connections(
            "self_url",
            k=5,
            recency_days=90,
            content_text="anything",
        )
    titles = {r.title for r in results}
    assert "Same article" not in titles
    assert "Other" in titles


def test_find_connections_no_query_text_lookups_raw_store(monkeypatch) -> None:
    """If content_text is None, we look up the content via raw_store.get_content_by_id."""
    from agent.memory.connections import find_connections

    fake_row = MagicMock()
    fake_row.title = "RAG article"
    fake_row.content_md = "Body content here."

    with (
        patch("agent.memory.connections.raw_store") as mock_rs,
        patch("agent.memory.connections.vector_store") as mock_vs,
    ):
        mock_rs.get_content_by_id.return_value = fake_row
        mock_vs.search.return_value = []
        mock_vs.search_notes.return_value = []
        results = find_connections("some_id", k=5, recency_days=90)

    mock_rs.get_content_by_id.assert_called_once_with("some_id")
    assert results == []


def test_find_connections_missing_content_returns_empty() -> None:
    """If raw_store can't find the content_id, return empty (no query text → no search)."""
    from agent.memory.connections import find_connections

    with patch("agent.memory.connections.raw_store") as mock_rs:
        mock_rs.get_content_by_id.return_value = None
        results = find_connections("missing_id", k=5, recency_days=90)
    assert results == []
