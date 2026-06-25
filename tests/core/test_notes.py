"""Tests for core.notes — save_note prepends newest notes at top."""

from pathlib import Path

import pytest

from core.notes import NoteRow, list_notes, read_note, save_note, update_note_content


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


# ── list_notes / read_note (per-note parser) ─────────────────────────────────


def test_list_notes_parses_two_entries(tmp_path):
    body = (
        "## Second Title\n"
        "> **Source:** The Batch | https://example.com/2\n\n"
        "Body two.\n"
        "\n---\n\n"
        "## First Title\n"
        "> **Source:** Medium | https://example.com/1\n\n"
        "Body one.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-22_notes.md").write_text(body, encoding="utf-8")

    notes = list_notes(notes_dir=tmp_path)

    assert [n.title for n in notes] == ["Second Title", "First Title"]
    assert notes[0].source == "The Batch"
    assert notes[0].url == "https://example.com/2"
    assert notes[1].source == "Medium"


def test_list_notes_keeps_body_with_embedded_separator_as_one_entry(tmp_path):
    """Real notes embed their own `---` rules + a trailing `Source:` line in the
    body (LLM-written markdown). Naive split-on-`---` would shred this into
    phantom entries; the start-signature parser must keep it as one note."""
    body = (
        "## Headroom Pipeline\n"
        "> **Source:** Knowledge Queue | https://kq.example/x\n\n"
        "Stage one does a thing.\n\n"
        "---\n\n"
        "Source: Knowledge Queue, Headroom article (kp_queue::abc)\n"
        "\n---\n\n"
        "## Next Note\n"
        "> **Source:** Medium | https://m.example/y\n\n"
        "Other body.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-18_notes.md").write_text(body, encoding="utf-8")

    notes = list_notes(notes_dir=tmp_path)

    assert len(notes) == 2
    assert notes[0].title == "Headroom Pipeline"
    assert "Stage one does a thing." in notes[0].body
    assert "Source: Knowledge Queue, Headroom article" in notes[0].body
    assert "## Next Note" not in notes[0].body


def test_list_notes_treats_empty_url_source_line_as_boundary(tmp_path):
    """User-generated notes carry a Source line with an empty URL after the
    pipe (`> **Source:** user note | `). That's still an entry boundary — a
    URL-required parser silently merges it into the previous note's body."""
    body = (
        "## Article Note\n"
        "> **Source:** Medium | https://m.example/a\n\n"
        "Article body.\n"
        "\n---\n\n"
        "## My Own Thought\n"
        "> **Source:** user note | \n\n"
        "A personal reflection.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-12_notes.md").write_text(body, encoding="utf-8")

    notes = list_notes(notes_dir=tmp_path)

    assert len(notes) == 2
    assert notes[1].title == "My Own Thought"
    assert notes[1].source == "user note"
    assert notes[1].url == ""
    assert "A personal reflection." in notes[1].body
    assert "## My Own Thought" not in notes[0].body


def test_read_note_round_trips_an_id_from_list(tmp_path):
    body = (
        "## My Note Title\n"
        "> **Source:** Medium | https://m.example/z\n\n"
        "The body.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-15_notes.md").write_text(body, encoding="utf-8")

    listed = list_notes(notes_dir=tmp_path)
    fetched = read_note(listed[0].note_id, notes_dir=tmp_path)

    assert isinstance(fetched, NoteRow)
    assert fetched.note_id == listed[0].note_id
    assert fetched.title == "My Note Title"


def test_list_notes_disambiguates_same_day_title_collision(tmp_path):
    body = (
        "## Same Title\n"
        "> **Source:** Medium | https://m.example/a\n\n"
        "Newer.\n"
        "\n---\n\n"
        "## Same Title\n"
        "> **Source:** Medium | https://m.example/b\n\n"
        "Older.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-10_notes.md").write_text(body, encoding="utf-8")

    notes = list_notes(notes_dir=tmp_path)

    ids = [n.note_id for n in notes]
    assert len(set(ids)) == 2, "colliding titles must get distinct ids"
    assert read_note(ids[1], notes_dir=tmp_path).body == "Older."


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


# ── session_id provenance (Source-line segment) ──────────────────────────────


def test_save_note_carries_session_id(tmp_path, monkeypatch):
    """save_note(session_id=...) round-trips through the parser."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    notes_module.save_note(
        content="Body.",
        article_title="With Session",
        article_url="https://x.example/a",
        source="Medium",
        session_id="s1",
    )

    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].session_id == "s1"
    assert notes[0].url == "https://x.example/a"


def test_old_two_field_source_line_still_parses(tmp_path):
    """Pre-existing 2-field Source line (no session segment) parses unchanged."""
    body = (
        "## Legacy Note\n"
        "> **Source:** Medium | https://x.example/z\n\n"
        "Body.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-20_notes.md").write_text(body, encoding="utf-8")

    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].source == "Medium"
    assert notes[0].url == "https://x.example/z"
    assert notes[0].session_id is None


def test_unverified_source_line_round_trips_empty_url(tmp_path, monkeypatch):
    """Unverified save: empty url + session segment survive the bare-pipe split."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    notes_module.save_note(
        content="Body.",
        article_title="Unverified Note",
        article_url="",
        source="user note (unverified)",
        session_id="s1",
    )

    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].url == ""
    assert notes[0].session_id == "s1"
    assert "(unverified)" in notes[0].source


def test_url_containing_literal_pipe_survives_parse(tmp_path):
    """A URL with a bare `|` (no surrounding spaces) must not be truncated —
    the spaced ` | ` delimiter split preserves it."""
    body = (
        "## Piped URL\n"
        "> **Source:** Medium | https://x.example/a?w=1|h=2\n\n"
        "Body.\n"
        "\n---\n\n"
    )
    (tmp_path / "2026-06-21_notes.md").write_text(body, encoding="utf-8")

    notes = list_notes(notes_dir=tmp_path)
    assert notes[0].url == "https://x.example/a?w=1|h=2"
    assert notes[0].source == "Medium"
