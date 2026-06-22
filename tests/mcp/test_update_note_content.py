"""TDD: update_note_content MCP tool — surgical replace inside a daily note."""

from pathlib import Path

import pytest

from mcp_server import tools


def _write_note(notes_dir: Path, date_str: str, body: str) -> Path:
    notes_dir.mkdir(parents=True, exist_ok=True)
    p = notes_dir / f"{date_str}_notes.md"
    p.write_text(body, encoding="utf-8")
    return p


def test_update_note_content_replaces_span(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    _write_note(notes_dir, "2026-06-22", "## Title\n\nFoo bar baz.\n\n---\n")

    out = tools.update_note_content(
        note_date="2026-06-22",
        old_str="Foo bar baz.",
        new_str="Foo BAR baz.",
        notes_dir=notes_dir,
    )

    assert out["note_date"] == "2026-06-22"
    text = (notes_dir / "2026-06-22_notes.md").read_text(encoding="utf-8")
    assert "Foo BAR baz." in text


def test_update_note_content_missing_note_raises_lookup_error(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    with pytest.raises(LookupError):
        tools.update_note_content(
            note_date="2026-06-22",
            old_str="anything",
            new_str="other",
            notes_dir=notes_dir,
        )


def test_update_note_content_ambiguous_raises_value_error(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    _write_note(notes_dir, "2026-06-22", "foo\nfoo\n")
    with pytest.raises(ValueError):
        tools.update_note_content(
            note_date="2026-06-22",
            old_str="foo",
            new_str="bar",
            notes_dir=notes_dir,
        )
