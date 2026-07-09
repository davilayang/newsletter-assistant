"""Migration: day-files → per-note files."""

from core.notes import list_notes

from scripts.migrate_notes_per_file import migrate


def test_migrate_writes_one_file_per_entry(tmp_path):
    day = tmp_path / "2026-06-22_notes.md"
    day.write_text(
        "## Second Note\n"
        "> **Source:** The Batch | https://example.com/2 | session:s2\n\n"
        "Second body.\n"
        "\n---\n\n"
        "## First Note\n"
        "> **Source:** Medium | https://example.com/1 | session:s1\n\n"
        "First body.\n"
        "\n---\n\n",
        encoding="utf-8",
    )

    day_files, notes_written, warnings = migrate(
        tmp_path, apply=True, delete_day_files=True
    )
    assert (day_files, notes_written, warnings) == (1, 2, [])
    assert not day.exists(), "day-file deleted after --apply --delete-day-files"


def test_migrate_apply_retains_day_file_by_default(tmp_path):
    """`--apply` alone must keep source day-files — deletion is opt-in via
    `--delete-day-files` so a silent parser skip can't lose data."""
    day = tmp_path / "2026-06-22_notes.md"
    day.write_text(
        "## X\n> **Source:** Medium | https://x/a\n\nBody.\n\n---\n\n",
        encoding="utf-8",
    )
    migrate(tmp_path, apply=True)  # no delete_day_files
    assert day.exists(), "day-file retained without --delete-day-files"
    assert list_notes(notes_dir=tmp_path)[0].title == "X"


def test_migrate_dry_run_is_noop(tmp_path):
    day = tmp_path / "2026-06-22_notes.md"
    day.write_text(
        "## X\n> **Source:** Medium | https://x/a\n\nBody.\n\n---\n\n",
        encoding="utf-8",
    )
    original = day.read_text(encoding="utf-8")

    day_files, notes_written, _ = migrate(tmp_path, apply=False)
    assert (day_files, notes_written) == (1, 1)
    assert day.read_text(encoding="utf-8") == original
    assert list(tmp_path.glob("2026-06-22_x-*.md")) == []


def test_migrate_is_idempotent(tmp_path):
    (tmp_path / "2026-06-22_notes.md").write_text(
        "## X\n> **Source:** Medium | https://x/a | session:s1\n\nBody.\n\n---\n\n",
        encoding="utf-8",
    )

    migrate(tmp_path, apply=True, delete_day_files=False)
    files1 = sorted(p.name for p in tmp_path.glob("2026-06-22_*.md"))

    migrate(tmp_path, apply=True, delete_day_files=False)
    files2 = sorted(p.name for p in tmp_path.glob("2026-06-22_*.md"))

    assert files1 == files2, "same input → same output filenames"


def test_migrate_preserves_session_id(tmp_path):
    (tmp_path / "2026-06-22_notes.md").write_text(
        "## Only\n> **Source:** Medium | https://x/a | session:sess-xyz\n\nBody.\n\n---\n\n",
        encoding="utf-8",
    )
    migrate(tmp_path, apply=True)
    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].session_id == "sess-xyz"


def test_migrate_handles_empty_url_source_line(tmp_path):
    (tmp_path / "2026-06-22_notes.md").write_text(
        "## Personal\n> **Source:** user note | \n\nReflection.\n\n---\n\n",
        encoding="utf-8",
    )
    migrate(tmp_path, apply=True)
    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].url == ""
    assert notes[0].source == "user note"
