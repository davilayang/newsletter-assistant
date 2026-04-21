"""Tests for core.notes — save_note prepends newest notes at top."""

from pathlib import Path

from core.notes import save_note


def test_save_note_creates_file(tmp_path, monkeypatch):
    monkeypatch.setattr("core.notes.NOTES_DIR", tmp_path)

    path = save_note("My note", "Title A", "https://example.com/a")

    assert path.exists()
    text = path.read_text()
    assert "## Title A" in text
    assert "https://example.com/a" in text
    assert "My note" in text


def test_save_note_prepends_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr("core.notes.NOTES_DIR", tmp_path)

    save_note("First note", "Article 1", "https://example.com/1")
    save_note("Second note", "Article 2", "https://example.com/2")

    files = list(tmp_path.glob("*_notes.md"))
    assert len(files) == 1

    text = files[0].read_text()
    pos_second = text.index("Article 2")
    pos_first = text.index("Article 1")
    assert pos_second < pos_first, "Newest note should appear before older note"


def test_save_note_preserves_existing_content(tmp_path, monkeypatch):
    monkeypatch.setattr("core.notes.NOTES_DIR", tmp_path)

    save_note("Content A", "Title A", "https://a.com")
    save_note("Content B", "Title B", "https://b.com")
    save_note("Content C", "Title C", "https://c.com")

    text = Path(list(tmp_path.glob("*_notes.md"))[0]).read_text()
    assert "Content A" in text
    assert "Content B" in text
    assert "Content C" in text
