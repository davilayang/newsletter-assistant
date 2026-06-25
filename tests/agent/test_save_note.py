"""Tests for save_note personal_connection extension (Task 11)."""

from pathlib import Path


def test_save_note_with_personal_connection(tmp_path: Path, monkeypatch) -> None:
    """personal_connection appears as a bolded line under the note body."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    path = notes_module.save_note(
        content="Article about RAG chunking patterns.",
        article_title="RAG chunking",
        article_url="https://example.com/rag",
        source="Medium",
        personal_connection="Ties to dbt ingestion redesign — slot-per-table parallelism applies.",
    )

    content = Path(path).read_text()
    assert "Ties to dbt ingestion redesign" in content
    assert "**Personal connection:**" in content


def test_save_note_without_personal_connection(tmp_path: Path, monkeypatch) -> None:
    """No personal_connection (None or empty) → no line written."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    path = notes_module.save_note(
        content="Article about RAG chunking patterns.",
        article_title="RAG chunking",
        article_url="https://example.com/rag",
        source="Medium",
    )

    content = Path(path).read_text()
    assert "**Personal connection:**" not in content


def test_save_note_with_empty_personal_connection(tmp_path: Path, monkeypatch) -> None:
    """Empty string for personal_connection → treated as None (no line)."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    path = notes_module.save_note(
        content="Article body.",
        article_title="Test",
        article_url="https://example.com/x",
        source="Medium",
        personal_connection="",
    )

    content = Path(path).read_text()
    assert "**Personal connection:**" not in content


# ── tool-level anchor resolution (provenance) ────────────────────────────────


def _seed_content(store, db_path, monkeypatch, cid, *, title, url, source_key):
    monkeypatch.setattr(store, "DB_PATH", db_path)
    store.upsert_content_stub(cid, source_key, title, url=url, db_path=db_path)


def test_save_note_tool_resolves_anchor_real_url_replaces_fabricated(
    tmp_path: Path, monkeypatch
) -> None:
    """A valid content_id makes the tool write the store's url, not the
    fabricated article_url the LLM handed over."""
    import core.notes as notes_module
    import knowledge.store as store

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)
    db = tmp_path / "raw.db"
    cid = "kp_queue::389d"
    _seed_content(
        store,
        db,
        monkeypatch,
        cid,
        title="Real Title",
        url="https://real.example/article",
        source_key="kp_queue",
    )

    import asyncio

    result = asyncio.run(
        save_note(
            None,
            note_text="A long enough note body about the article.",
            article_title="Note",
            article_url="https://www.youtube.com/watch?v=kp_queue::389d",
            source="YouTube",
            content_ids=[cid],
        )
    )

    assert "saved" in result.lower()
    notes = notes_module.list_notes(notes_dir=tmp_path)
    assert notes[0].url == "https://real.example/article"
    assert "youtube.com/watch?v=kp_queue" not in notes[0].url
    assert notes[0].session_id == "s1"


def test_save_note_tool_unverified_keeps_save_drops_fabricated_url(
    tmp_path: Path, monkeypatch
) -> None:
    """No id resolves → note still saved, url empty + source flagged
    (unverified), never the fabricated string."""
    import asyncio

    import core.notes as notes_module
    import knowledge.store as store

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)
    # Empty db → nothing resolves.
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "empty.db")

    result = asyncio.run(
        save_note(
            None,
            note_text="A note about something never fetched in-session.",
            article_title="Orphan Note",
            article_url="https://knowledge-queue.example/fake",
            source="YouTube",
            content_ids=["does-not-exist"],
        )
    )

    assert "saved" in result.lower()
    notes = notes_module.list_notes(notes_dir=tmp_path)
    assert notes[0].url == ""
    assert "knowledge-queue.example" not in notes[0].url
    assert "(unverified)" in notes[0].source
    assert notes[0].session_id == "s1"
