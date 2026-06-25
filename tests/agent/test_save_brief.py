"""Tests for the save_brief voice-agent function-tool wiring (Task #35)."""

import asyncio

from pathlib import Path

import pytest


def _seed_content(db_path: Path, source_key: str, url: str) -> str:
    """Insert a real contents row and return its content_id."""
    from knowledge.store import make_content_id, upsert_content_stub

    cid = make_content_id(source_key, url)
    upsert_content_stub(cid, source_key, title="Seeded", url=url, db_path=db_path)
    return cid


def test_save_brief_drops_content_id_absent_from_store(
    tmp_path: Path, monkeypatch
) -> None:
    """An LLM-supplied content_id with no matching contents row is dropped;
    only ids the store can validate are persisted."""
    import core.briefs as briefs_module
    import knowledge.store as store_module

    db = tmp_path / "raw.db"
    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)
    monkeypatch.setattr(store_module, "DB_PATH", db)

    valid = _seed_content(db, "medium", "https://medium.com/p/real")
    bogus = "kp_queue::389d130d-80d3-b0d6-e49aa8ba2fa8"  # truncated UUID, no row

    from agent.tools import save_brief

    asyncio.run(
        save_brief(
            None,
            title="Prompt optimisation for the voice agent",
            question="How would DSPy-style optimisation apply to the agent prompt?",
            body="Investigate whether declarative prompt optimisation helps here.",
            content_ids=[valid, bogus],
        )
    )

    from core.briefs import list_briefs

    briefs = list_briefs(briefs_dir=tmp_path)
    assert len(briefs) == 1
    assert briefs[0].content_ids == [valid]


def test_save_brief_anchors_active_content_over_mangled_llm_id(
    tmp_path: Path, monkeypatch
) -> None:
    """When the LLM hands in a truncated/mangled id but the session has a
    validated active content id, the brief anchors against the active id."""
    import core.briefs as briefs_module
    import knowledge.store as store_module

    from agent import tracing
    from agent.tools._common import (
        clear_active_content_id,
        set_active_content_id,
    )

    db = tmp_path / "raw.db"
    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)
    monkeypatch.setattr(store_module, "DB_PATH", db)
    real = _seed_content(db, "kp_queue", "https://notion.so/real-page")

    monkeypatch.setattr(tracing, "_session_id", "sess-anchor")
    set_active_content_id("sess-anchor", real)

    from agent.tools import save_brief

    try:
        asyncio.run(
            save_brief(
                None,
                title="DSPy for the voice agent",
                question="How would DSPy-style optimisation apply here?",
                body="Investigate declarative prompt optimisation for the agent.",
                content_ids=["kp_queue::389d130d-80d3-b0d6-e49aa8ba2fa8"],  # mangled
            )
        )
    finally:
        clear_active_content_id("sess-anchor")

    from core.briefs import list_briefs

    briefs = list_briefs(briefs_dir=tmp_path)
    assert briefs[0].content_ids == [real]


def test_save_brief_raises_when_no_content_anchor_validates(
    tmp_path: Path, monkeypatch
) -> None:
    """No active content and every LLM-supplied id is unknown → fail loudly
    instead of writing an anchorless brief."""
    import core.briefs as briefs_module
    import knowledge.store as store_module

    from livekit.agents import ToolError

    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)
    monkeypatch.setattr(store_module, "DB_PATH", tmp_path / "raw.db")

    from agent.tools import save_brief

    with pytest.raises(ToolError):
        asyncio.run(
            save_brief(
                None,
                title="Anchorless",
                question="Will this be rejected?",
                body="Body that should never be written without a valid anchor.",
                content_ids=["medium:abc123"],  # no contents row exists
            )
        )
    assert list(tmp_path.glob("*.md")) == []


def test_save_brief_tool_persists_brief_and_returns_confirmation(
    tmp_path: Path, monkeypatch
) -> None:
    """save_brief tool writes a brief to disk and returns a confirmation string."""
    import core.briefs as briefs_module
    import knowledge.store as store_module

    db = tmp_path / "raw.db"
    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)
    monkeypatch.setattr(store_module, "DB_PATH", db)
    anchor = _seed_content(db, "medium", "https://medium.com/p/wiki-retrieval")

    from agent.tools import save_brief

    result = asyncio.run(
        save_brief(
            None,
            title="When to delegate retrieval to the wiki layer",
            question=(
                "Should retrieval over recurring entities go through the wiki "
                "summary rather than chunk vectors?"
            ),
            body=(
                "Investigate whether wiki-page-level retrieval outperforms "
                "chunk vectors for repeated entity queries — start with the "
                "wiki synthesis design notes."
            ),
            content_ids=[anchor],
            opening_moves=["Read wiki synthesis design notes"],
        )
    )

    assert "saved" in result.lower()
    files = list(tmp_path.glob("*.md"))
    assert len(files) == 1, f"expected one brief file, got {files}"
