"""Tests for save_note personal_connection extension (Task 11)."""

import asyncio

from pathlib import Path


def _seed_content(db_path: Path, source_key: str, url: str) -> str:
    from knowledge.store import make_content_id, upsert_content_stub

    cid = make_content_id(source_key, url)
    upsert_content_stub(cid, source_key, title="Seeded", url=url, db_path=db_path)
    return cid


def test_save_note_source_derived_from_active_content(
    tmp_path: Path, monkeypatch
) -> None:
    """The note's source chip is the subscription label of the active content,
    not the free-text label the model passed in."""
    import core.notes as notes_module
    import knowledge.store as store_module

    from agent import tracing
    from agent.tools._common import clear_active_content_id, set_active_content_id

    db = tmp_path / "raw.db"
    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(store_module, "DB_PATH", db)
    cid = _seed_content(db, "kp_queue", "https://notion.so/queued-item")

    monkeypatch.setattr(tracing, "_session_id", "sess-note")
    set_active_content_id("sess-note", cid)

    from agent.tools import save_note

    try:
        asyncio.run(
            save_note(
                None,
                note_text="A detailed note about the queued item and its ideas.",
                article_title="Queued item",
                article_url="https://notion.so/queued-item",
                source="Personal Knowledge OS",  # wrong label the model invented
            )
        )
    finally:
        clear_active_content_id("sess-note")

    from core.notes import list_notes

    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].source == "Knowledge Queue"


def test_save_note_falls_back_to_llm_source_without_active_content(
    tmp_path: Path, monkeypatch
) -> None:
    """No active content (user-pasted) → the LLM-supplied source is kept."""
    import core.notes as notes_module

    from agent import tracing

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", None)

    from agent.tools import save_note

    asyncio.run(
        save_note(
            None,
            note_text="A note about a one-off article the user pasted in.",
            article_title="One-off",
            article_url="https://example.com/one-off",
            source="Medium",
        )
    )

    from core.notes import list_notes

    assert list_notes(notes_dir=tmp_path)[0].source == "Medium"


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
