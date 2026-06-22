"""Tests for core.notes — save_note prepends newest notes at top."""

from pathlib import Path

import pytest

from core.notes import save_note, update_note_content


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


# ── update_note_content ──────────────────────────────────────────────────────


def _write_note(tmp_path: Path, date_str: str, body: str) -> Path:
    p = tmp_path / f"{date_str}_notes.md"
    p.write_text(body, encoding="utf-8")
    return p


def test_update_note_content_replaces_matching_span(tmp_path):
    body = "## Title\n\nFoo bar baz.\n\n---\n"
    _write_note(tmp_path, "2026-06-22", body)

    out = update_note_content(
        note_date="2026-06-22",
        old_str="Foo bar baz.",
        new_str="Foo BAR baz.",
        notes_dir=tmp_path,
    )

    assert out is not None
    text = (tmp_path / "2026-06-22_notes.md").read_text(encoding="utf-8")
    assert "Foo BAR baz." in text
    assert "Foo bar baz." not in text


def test_update_note_content_returns_none_when_no_note_for_date(tmp_path):
    out = update_note_content(
        note_date="2026-06-22",
        old_str="anything",
        new_str="other",
        notes_dir=tmp_path,
    )
    assert out is None


def test_update_note_content_raises_on_no_match(tmp_path):
    _write_note(tmp_path, "2026-06-22", "Hello world\n")
    with pytest.raises(ValueError, match="no match"):
        update_note_content(
            note_date="2026-06-22",
            old_str="absent",
            new_str="x",
            notes_dir=tmp_path,
        )


def test_update_note_content_raises_on_ambiguous_match(tmp_path):
    _write_note(tmp_path, "2026-06-22", "foo\nfoo\n")
    with pytest.raises(ValueError, match="ambiguous"):
        update_note_content(
            note_date="2026-06-22",
            old_str="foo",
            new_str="bar",
            notes_dir=tmp_path,
        )


def test_update_note_content_rejects_non_iso_date(tmp_path):
    """note_date is concatenated into the filepath — validate ISO YYYY-MM-DD
    to block path traversal via LLM-supplied values like '../briefs/x'."""
    with pytest.raises(ValueError, match="ISO YYYY-MM-DD"):
        update_note_content(
            note_date="../briefs/2026-06-22",
            old_str="x",
            new_str="y",
            notes_dir=tmp_path,
        )


def test_update_note_content_write_is_atomic_under_simulated_failure(
    tmp_path, monkeypatch
):
    """If os.replace fails mid-write, the original file must remain intact —
    no truncated/half-written notes file."""
    _write_note(tmp_path, "2026-06-22", "original body\n")
    original = (tmp_path / "2026-06-22_notes.md").read_text(encoding="utf-8")

    import os

    real_replace = os.replace

    def boom(src, dst):
        # Simulate failure between tempfile write and rename.
        raise OSError("disk full")

    monkeypatch.setattr("core.notes.os.replace", boom)

    with pytest.raises(OSError, match="disk full"):
        update_note_content(
            note_date="2026-06-22",
            old_str="original body",
            new_str="patched body",
            notes_dir=tmp_path,
        )

    # File on disk is still the original — atomicity preserved.
    assert (tmp_path / "2026-06-22_notes.md").read_text(encoding="utf-8") == original
    # Tempfile cleaned up.
    leftover = list(tmp_path.glob(".2026-06-22_notes.md.*.tmp"))
    assert leftover == []
    # Restore so other tests aren't affected.
    monkeypatch.setattr("core.notes.os.replace", real_replace)
