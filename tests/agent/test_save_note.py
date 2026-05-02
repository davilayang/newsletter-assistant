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
