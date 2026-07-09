"""TDD: update_note_content MCP tool — surgical replace inside a single note."""

from pathlib import Path

import pytest

from core.notes import save_note
from mcp_server import tools


def _seed(notes_dir: Path, title: str, body: str) -> Path:
    return save_note(
        body,
        title,
        "https://example.com/a",
        session_id="s1",
        notes_dir=notes_dir,
    )


def test_update_note_content_replaces_span(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    path = _seed(notes_dir, "T", "Foo bar baz.")

    out = tools.update_note_content(
        note_id=path.stem,
        old_str="Foo bar baz.",
        new_str="Foo BAR baz.",
        notes_dir=notes_dir,
    )

    assert out["note_id"] == path.stem
    text = path.read_text(encoding="utf-8")
    assert "Foo BAR baz." in text


def test_update_note_content_missing_note_raises_lookup_error(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    with pytest.raises(LookupError):
        tools.update_note_content(
            note_id="2026-06-22_missing-abcdef",
            old_str="anything",
            new_str="other",
            notes_dir=notes_dir,
        )


def test_update_note_content_ambiguous_raises_value_error(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    path = _seed(notes_dir, "T", "foo\nfoo\n")
    with pytest.raises(ValueError):
        tools.update_note_content(
            note_id=path.stem,
            old_str="foo",
            new_str="bar",
            notes_dir=notes_dir,
        )
