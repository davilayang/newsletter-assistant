"""Migration: add a `note_id` header line to note files that lack one."""

from core.notes import read_note

from scripts.migrate_note_id_header import migrate

_STEM = "2026-06-22_my-note-abc123"
_TEXT = "---\ntitle: My Note\ndate: '2026-06-22'\n---\n\nBody line.\n"


def test_apply_inserts_one_line_and_is_idempotent(tmp_path):
    note = tmp_path / f"{_STEM}.md"
    note.write_text(_TEXT, encoding="utf-8")
    (tmp_path / "README.md").write_text(_TEXT, encoding="utf-8")

    assert migrate(tmp_path, apply=True) == (1, 1, 1)
    assert note.read_text(encoding="utf-8") == _TEXT.replace(
        "---\n", f"---\nnote_id: {_STEM}\n", 1
    )
    assert read_note(_STEM, notes_dir=tmp_path).note_id == _STEM
    assert migrate(tmp_path, apply=True) == (1, 0, 1)


def test_dry_run_writes_nothing(tmp_path):
    note = tmp_path / f"{_STEM}.md"
    note.write_text(_TEXT, encoding="utf-8")
    assert migrate(tmp_path) == (1, 1, 0)
    assert note.read_text(encoding="utf-8") == _TEXT
