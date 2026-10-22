"""Tests for the save_brief voice-agent function-tool wiring (Task #35)."""

import asyncio

from pathlib import Path


def _seed_content(
    db_path: Path, source_key: str, url: str, title: str = "Seeded"
) -> str:
    """Insert a real contents row and return its content_id."""
    from knowledge.store import make_content_id, upsert_content_stub

    cid = make_content_id(source_key, url)
    upsert_content_stub(cid, source_key, title=title, url=url, db_path=db_path)
    return cid


def _save_brief_with(monkeypatch, tmp_path, *, active=None, **kwargs):
    """Drive the save_brief tool with an optional active content id set."""
    import core.briefs as briefs_module

    from agent.tools import save_brief

    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)
    if active is not None:
        from agent import tracing
        from agent.tools._common import set_active_content_id

        monkeypatch.setattr(tracing, "_session_id", "sess-c")
        set_active_content_id("sess-c", active)
    payload = dict(
        title="DSPy for the voice agent",
        question="How would DSPy-style optimisation apply here?",
        body="Investigate declarative prompt optimisation for the agent.",
    )
    payload.update(kwargs)
    try:
        return asyncio.run(save_brief(None, **payload))
    finally:
        if active is not None:
            from agent.tools._common import clear_active_content_id

            clear_active_content_id("sess-c")


def test_save_brief_falls_back_to_validated_active_when_llm_id_bogus(
    tmp_path: Path, monkeypatch
) -> None:
    """LLM hands a bogus id, but the session has a validated active content id
    → the brief anchors against the active id, not the bogus one."""
    import knowledge.store as store_module

    from core.briefs import list_briefs

    db = tmp_path / "raw.db"
    monkeypatch.setattr(store_module, "DB_PATH", db)
    real = _seed_content(db, "kp_queue", "https://notion.so/real")

    _save_brief_with(
        monkeypatch,
        tmp_path,
        active=real,
        content_ids=["kp_queue::389d130d-80d3-b0d6-e49aa8ba2fa8"],  # mangled, no row
    )

    assert list_briefs(briefs_dir=tmp_path)[0].content_ids == [real]


def test_save_brief_stores_title_and_source_provenance(
    tmp_path: Path, monkeypatch
) -> None:
    """A validated anchor records {title, url, source} in related_artifacts so a
    later session can recover the source even if the id is wrong."""
    import knowledge.store as store_module

    from core.briefs import list_briefs

    db = tmp_path / "raw.db"
    monkeypatch.setattr(store_module, "DB_PATH", db)
    real = _seed_content(db, "kp_queue", "https://notion.so/p", title="Maranasati talk")

    _save_brief_with(monkeypatch, tmp_path, active=real, content_ids=[real])

    art = list_briefs(briefs_dir=tmp_path)[0].related_artifacts
    assert art is not None
    assert art[0]["title"] == "Maranasati talk"
    assert art[0]["source"] == "Knowledge Queue"  # kp_queue's subscription label


def test_save_brief_validated_llm_id_leads_over_active(
    tmp_path: Path, monkeypatch
) -> None:
    """A validated LLM id is the user's named item; a stale-but-valid active id
    must not pollute the anchor set."""
    import knowledge.store as store_module

    from core.briefs import list_briefs

    db = tmp_path / "raw.db"
    monkeypatch.setattr(store_module, "DB_PATH", db)
    active = _seed_content(db, "medium", "https://medium.com/p/stale")
    named = _seed_content(db, "kp_queue", "https://notion.so/named")

    _save_brief_with(monkeypatch, tmp_path, active=active, content_ids=[named])

    assert list_briefs(briefs_dir=tmp_path)[0].content_ids == [named]


def test_save_brief_never_blocks_when_nothing_validates(
    tmp_path: Path, monkeypatch
) -> None:
    """No active id, bogus LLM id → brief still saved (best-effort), no
    provenance, no exception."""
    import knowledge.store as store_module

    from core.briefs import list_briefs

    monkeypatch.setattr(store_module, "DB_PATH", tmp_path / "raw.db")

    _save_brief_with(monkeypatch, tmp_path, content_ids=["medium:abc123"])

    rows = list_briefs(briefs_dir=tmp_path)
    assert len(rows) == 1
    assert rows[0].content_ids == ["medium:abc123"]
    assert rows[0].related_artifacts is None


def test_save_brief_tool_persists_brief_and_returns_confirmation(
    tmp_path: Path, monkeypatch
) -> None:
    """save_brief tool writes a brief to disk and returns a confirmation string."""
    import core.briefs as briefs_module

    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)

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
            content_ids=["medium:abc123"],
            opening_moves=["Read wiki synthesis design notes"],
        )
    )

    assert "saved" in result.lower()
    files = list(tmp_path.glob("*.md"))
    assert len(files) == 1, f"expected one brief file, got {files}"


def test_save_brief_tool_unverified_keeps_save_no_body_mutation(
    tmp_path: Path, monkeypatch
) -> None:
    """No content_id resolves → brief saved with raw ids, related_artifacts
    None, session_id written, body byte-identical to what the LLM passed."""
    import core.briefs as briefs_module
    import knowledge.store as store

    from agent import tracing
    from agent.tools import save_brief

    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "empty.db")

    body = "Investigate whether wiki retrieval beats chunk vectors. Start here."
    asyncio.run(
        save_brief(
            None,
            title="Wiki vs chunk retrieval",
            question="Does wiki-level retrieval beat chunk vectors?",
            body=body,
            content_ids=["does-not-exist"],
        )
    )

    rows = briefs_module.list_briefs(briefs_dir=tmp_path)
    assert len(rows) == 1
    row = rows[0]
    assert row.related_artifacts is None
    assert row.content_ids == ["does-not-exist"]
    assert row.session_id == "s1"
    assert row.body == body


def test_save_brief_tool_confirms_with_the_title_not_the_file_path(
    tmp_path: Path, monkeypatch
) -> None:
    """The confirmation is what the agent may speak, so it names the brief by
    title; the file path is internal and is never spoken."""
    import core.briefs as briefs_module

    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)

    from agent.tools import save_brief

    result = asyncio.run(
        save_brief(
            None,
            title="When to delegate retrieval to the wiki layer",
            question="Should repeated entity queries go through the wiki?",
            body="Start with the wiki synthesis design notes.",
            content_ids=["medium:abc123"],
        )
    )

    assert result == 'Saved brief: "When to delegate retrieval to the wiki layer".'
