from pathlib import Path

import pytest

from newsletter_mcp import tools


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
        # Phase 1: only articles + notes are searchable. Sessions return in Phase 2.
        assert item["kind"] in {"article", "note"}
        assert item["uri"].startswith(("article://", "note://"))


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
