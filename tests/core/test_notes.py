"""Tests for core.notes — per-note file storage under data/notes/."""

from datetime import datetime, timezone

import pytest
import yaml

from core.notes import (
    NoteRow,
    list_notes,
    read_note,
    save_note,
    set_note_entities,
    set_note_promote,
    update_note_content,
)

# ── save_note ────────────────────────────────────────────────────────────────


def test_save_note_writes_one_file_per_note(tmp_path):
    save_note(
        "First body.",
        "Title A",
        "https://example.com/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    save_note(
        "Second body.",
        "Title B",
        "https://example.com/b",
        session_id="s1",
        notes_dir=tmp_path,
    )

    files = sorted(tmp_path.glob("*.md"))
    assert len(files) == 2, "each save_note should produce its own file"


def test_save_note_filename_stable_across_repeated_saves(tmp_path):
    """Same (title, session_id, date, body) → same filename (idempotent overwrite)."""
    now = datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc)
    p1 = save_note(
        "Same body.",
        "My Title",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        now=now,
    )
    p2 = save_note(
        "Same body.",
        "My Title",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        now=now,
    )
    assert p1 == p2
    assert len(list(tmp_path.glob("*.md"))) == 1


def test_save_note_same_title_and_session_different_bodies_get_distinct_files(tmp_path):
    """Older notes have session_id=None; body-in-shortid prevents collapsing
    multiple sub-notes saved under the same article title."""
    now = datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc)
    p1 = save_note(
        "First sub-note body.",
        "Top 20 AI Projects",
        "https://x/a",
        session_id=None,
        notes_dir=tmp_path,
        now=now,
    )
    p2 = save_note(
        "Second sub-note body.",
        "Top 20 AI Projects",
        "https://x/a",
        session_id=None,
        notes_dir=tmp_path,
        now=now,
    )
    assert p1 != p2
    assert len(list(tmp_path.glob("*.md"))) == 2


def test_save_note_same_title_different_session_gets_distinct_files(tmp_path):
    now = datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc)
    p1 = save_note(
        "b.",
        "Same Title",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        now=now,
    )
    p2 = save_note(
        "b.",
        "Same Title",
        "https://x/a",
        session_id="s2",
        notes_dir=tmp_path,
        now=now,
    )
    assert p1 != p2
    assert len(list(tmp_path.glob("*.md"))) == 2


def test_save_note_writes_yaml_frontmatter(tmp_path):
    now = datetime(2026, 7, 9, 14, 23, tzinfo=timezone.utc)
    path = save_note(
        "Body prose.",
        "My Note",
        "https://example.com/x",
        source="The Batch",
        session_id="sess-1",
        notes_dir=tmp_path,
        now=now,
    )
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    head, _, _ = text[4:].partition("\n---\n")
    fm = yaml.safe_load(head)
    assert fm["title"] == "My Note"
    assert fm["date"] == "2026-07-09"
    assert fm["source"] == "The Batch"
    assert fm["url"] == "https://example.com/x"
    assert fm["session_id"] == "sess-1"
    assert fm["entities"] == []
    assert fm["promote"] is False
    assert fm["updated_at"] == "2026-07-09T14:23:00+00:00"


def test_save_note_folds_personal_connection_into_body(tmp_path):
    path = save_note(
        "Article summary.",
        "T",
        "https://x/a",
        personal_connection="Ties to my prompt-eval work.",
        notes_dir=tmp_path,
    )
    body = path.read_text(encoding="utf-8").split("\n---\n\n", 1)[1]
    assert "Article summary." in body
    assert "**Personal connection:** Ties to my prompt-eval work." in body


def test_save_note_filename_matches_expected_shape(tmp_path):
    now = datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc)
    path = save_note(
        "b.",
        "Agent Harness",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        now=now,
    )
    assert path.name.startswith("2026-07-09_agent-harness-")
    assert path.name.endswith(".md")
    # shortid is exactly 6 hex chars between the slug and .md
    stem = path.stem
    tail = stem.rsplit("-", 1)[1]
    assert len(tail) == 6
    assert all(c in "0123456789abcdef" for c in tail)


# ── list_notes / read_note ──────────────────────────────────────────────────


def test_list_notes_returns_newest_first_across_files(tmp_path):
    save_note(
        "old",
        "Old",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        now=datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc),
    )
    save_note(
        "mid",
        "Mid",
        "https://x/b",
        session_id="s1",
        notes_dir=tmp_path,
        now=datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc),
    )
    save_note(
        "new",
        "New",
        "https://x/c",
        session_id="s1",
        notes_dir=tmp_path,
        now=datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc),
    )
    notes = list_notes(notes_dir=tmp_path)
    assert [n.title for n in notes] == ["New", "Mid", "Old"]


def test_list_notes_sorted_by_created_date_not_updated_at(tmp_path):
    """List order tracks creation date (frontmatter `date`), not mutation
    freshness. A promote flip on an older note must NOT reshuffle it to the
    top — otherwise the group-by-created-date headers get interleaved and
    the visible position no longer matches the date chip."""
    from core.notes import set_note_promote

    save_note(
        "old",
        "Old",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        now=datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc),
    )
    save_note(
        "new",
        "New",
        "https://x/b",
        session_id="s1",
        notes_dir=tmp_path,
        now=datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc),
    )
    # Promote the OLDER note LATER — its updated_at is now newer than the
    # newer-by-creation-date note's. Position must still be [New, Old].
    old_id = next(p.stem for p in tmp_path.glob("2026-06-01_*"))
    set_note_promote(
        old_id,
        True,
        notes_dir=tmp_path,
        now=datetime(2026, 7, 10, 12, 0, tzinfo=timezone.utc),
    )

    notes = list_notes(notes_dir=tmp_path)
    assert [n.title for n in notes] == ["New", "Old"]


def test_list_notes_returns_empty_when_dir_missing(tmp_path):
    missing = tmp_path / "does-not-exist"
    assert list_notes(notes_dir=missing) == []


def test_list_notes_skips_non_matching_filenames(tmp_path):
    """Stray files (README.md, legacy day-file, tempfiles) must be ignored."""
    (tmp_path / "README.md").write_text("not a note\n")
    (tmp_path / "2026-06-22_notes.md").write_text("legacy day-file\n")
    save_note(
        "b.",
        "Real Note",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    notes = list_notes(notes_dir=tmp_path)
    assert len(notes) == 1
    assert notes[0].title == "Real Note"


def test_read_note_round_trips(tmp_path):
    path = save_note(
        "The body.",
        "My Note Title",
        "https://m.example/z",
        session_id="s1",
        notes_dir=tmp_path,
    )
    fetched = read_note(path.stem, notes_dir=tmp_path)
    assert isinstance(fetched, NoteRow)
    assert fetched.title == "My Note Title"
    assert fetched.url == "https://m.example/z"
    assert fetched.session_id == "s1"
    assert "The body." in fetched.body


def test_read_note_returns_none_for_unknown_id(tmp_path):
    assert read_note("2026-07-09_nope-abcdef", notes_dir=tmp_path) is None


def test_read_note_rejects_invalid_id_shape(tmp_path):
    assert read_note("not-a-valid-id", notes_dir=tmp_path) is None


@pytest.mark.parametrize(
    "malicious_id",
    [
        "2026-07-09_../../../etc/passwd-abcdef",
        "2026-07-09_..-abcdef",
        "2026-07-09_foo/bar-abcdef",
        "2026-07-09_foo\\bar-abcdef",
        "2026-07-09_foo.bar-abcdef",
    ],
)
def test_read_note_rejects_path_traversal_ids(tmp_path, malicious_id):
    """`note_id` from an MCP caller must not smuggle `..` or path separators
    through the regex into filesystem I/O outside notes_dir."""
    assert read_note(malicious_id, notes_dir=tmp_path) is None


@pytest.mark.parametrize(
    "malicious_id",
    [
        "2026-07-09_../../../etc/passwd-abcdef",
        "2026-07-09_foo/bar-abcdef",
        "2026-07-09_foo.bar-abcdef",
    ],
)
def test_update_note_content_rejects_path_traversal_ids(tmp_path, malicious_id):
    with pytest.raises(ValueError, match="note_id must match"):
        update_note_content(
            note_id=malicious_id,
            old_str="x",
            new_str="y",
            notes_dir=tmp_path,
        )


def test_list_notes_carries_frontmatter_fields(tmp_path):
    save_note(
        "b.",
        "Titled",
        "https://x/a",
        source="Medium",
        session_id="s1",
        notes_dir=tmp_path,
    )
    note = list_notes(notes_dir=tmp_path)[0]
    assert note.source == "Medium"
    assert note.session_id == "s1"
    assert note.entities == ()
    assert note.promote is False
    assert note.updated_at is not None


def test_list_notes_reads_entities_and_promote_from_frontmatter(tmp_path):
    save_note(
        "b.",
        "Tagged",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
        entities=["agent harness", "HARNESS.md"],
        promote=True,
    )
    note = list_notes(notes_dir=tmp_path)[0]
    assert note.entities == ("agent harness", "HARNESS.md")
    assert note.promote is True


def test_list_notes_tolerates_url_with_literal_pipe(tmp_path):
    """YAML frontmatter carries the URL verbatim — a `|` in it isn't a
    delimiter to strip."""
    save_note(
        "b.",
        "Piped",
        "https://x.example/a?w=1|h=2",
        session_id="s1",
        notes_dir=tmp_path,
    )
    note = list_notes(notes_dir=tmp_path)[0]
    assert note.url == "https://x.example/a?w=1|h=2"


def test_list_notes_preserves_empty_url(tmp_path):
    """Unverified saves (empty url) round-trip an empty string, not None."""
    save_note(
        "b.",
        "Unverified",
        "",
        source="user note (unverified)",
        session_id="s1",
        notes_dir=tmp_path,
    )
    note = list_notes(notes_dir=tmp_path)[0]
    assert note.url == ""
    assert "(unverified)" in note.source


# ── update_note_content ─────────────────────────────────────────────────────


def test_update_note_content_replaces_matching_span(tmp_path):
    path = save_note(
        "Foo bar baz.",
        "T",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    out = update_note_content(
        note_id=path.stem,
        old_str="Foo bar baz.",
        new_str="Foo BAR baz.",
        notes_dir=tmp_path,
    )
    assert out is not None
    text = path.read_text(encoding="utf-8")
    assert "Foo BAR baz." in text
    assert "Foo bar baz." not in text


def test_update_note_content_returns_none_when_note_absent(tmp_path):
    out = update_note_content(
        note_id="2026-07-09_missing-abcdef",
        old_str="anything",
        new_str="other",
        notes_dir=tmp_path,
    )
    assert out is None


def test_update_note_content_raises_on_no_match(tmp_path):
    path = save_note(
        "hello",
        "T",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    with pytest.raises(ValueError, match="no match"):
        update_note_content(
            note_id=path.stem,
            old_str="absent",
            new_str="x",
            notes_dir=tmp_path,
        )


def test_update_note_content_raises_on_ambiguous_match(tmp_path):
    path = save_note(
        "foo\nfoo\n",
        "T",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    with pytest.raises(ValueError, match="ambiguous"):
        update_note_content(
            note_id=path.stem,
            old_str="foo",
            new_str="bar",
            notes_dir=tmp_path,
        )


def test_update_note_content_rejects_bad_id_shape(tmp_path):
    """note_id is concatenated into the filepath — reject anything that
    isn't the per-note filename stem to block path traversal."""
    with pytest.raises(ValueError, match="note_id must match"):
        update_note_content(
            note_id="../briefs/some-brief",
            old_str="x",
            new_str="y",
            notes_dir=tmp_path,
        )


def test_update_note_content_cannot_touch_frontmatter(tmp_path):
    """Edit-tool semantics apply to the body only — a caller matching a YAML
    frontmatter key (`title:`) with a unique substring must NOT be able to
    rewrite the structured metadata."""
    path = save_note(
        "safe body text.",
        "Original Title",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    with pytest.raises(ValueError, match="no match"):
        update_note_content(
            note_id=path.stem,
            old_str="title: Original Title",
            new_str="title: Hijacked",
            notes_dir=tmp_path,
        )
    # Reload the note — title survived intact.
    from core.notes import read_note as _read

    assert _read(path.stem, notes_dir=tmp_path).title == "Original Title"


def test_update_note_content_atomic_under_simulated_failure(tmp_path, monkeypatch):
    path = save_note(
        "original body",
        "T",
        "https://x/a",
        session_id="s1",
        notes_dir=tmp_path,
    )
    original = path.read_text(encoding="utf-8")

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("core.notes.os.replace", boom)

    with pytest.raises(OSError, match="disk full"):
        update_note_content(
            note_id=path.stem,
            old_str="original body",
            new_str="patched body",
            notes_dir=tmp_path,
        )

    assert path.read_text(encoding="utf-8") == original
    leftover = list(tmp_path.glob(f".{path.name}.*.tmp"))
    assert leftover == []


# ── set_note_promote ─────────────────────────────────────────────────────────


def test_set_note_promote_flips_flag_preserves_body_and_other_fm(tmp_path):
    """Round-trip promote false → true → false, verify body + other frontmatter
    survives untouched. RED-1 slice of NA-2."""
    path = save_note(
        "Body about wiki promotion.",
        "Wiki Promotion",
        "https://example.com/x",
        "Medium",
        session_id="s1",
        entities=["wiki", "promotion"],
        notes_dir=tmp_path,
    )
    note_id = path.stem

    row = set_note_promote(note_id, True, notes_dir=tmp_path)
    assert row is not None
    assert row.promote is True
    assert row.title == "Wiki Promotion"
    assert row.entities == ("wiki", "promotion")
    assert "Body about wiki promotion." in row.body

    row2 = set_note_promote(note_id, False, notes_dir=tmp_path)
    assert row2 is not None
    assert row2.promote is False


def test_set_note_promote_missing_note_returns_none(tmp_path):
    result = set_note_promote("2026-01-01_nonexistent-abcdef", True, notes_dir=tmp_path)
    assert result is None


def test_set_note_promote_rejects_bad_note_id(tmp_path):
    with pytest.raises(ValueError, match="note_id must match"):
        set_note_promote("../../../etc/passwd", True, notes_dir=tmp_path)


def test_set_note_promote_yaml_round_trip_preserves_all_fields(tmp_path):
    """set_note_promote is the FIRST write path to round-trip through
    yaml.safe_load/safe_dump — verify every non-target field survives."""
    path = save_note(
        "Body about wiki.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        entities=["alpha", "beta", "gamma"],
        notes_dir=tmp_path,
        now=datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc),
    )
    before = read_note(path.stem, notes_dir=tmp_path)
    assert before is not None

    set_note_promote(
        path.stem,
        True,
        notes_dir=tmp_path,
        now=datetime(2026, 7, 9, 11, 0, tzinfo=timezone.utc),
    )
    after = read_note(path.stem, notes_dir=tmp_path)
    assert after is not None

    assert after.title == before.title
    assert after.date == before.date
    assert after.source == before.source
    assert after.url == before.url
    assert after.session_id == before.session_id
    assert after.entities == before.entities
    assert after.entities == ("alpha", "beta", "gamma")
    assert after.body == before.body
    assert after.promote is True
    assert after.updated_at is not None and before.updated_at is not None
    assert after.updated_at > before.updated_at


# ── set_note_entities ────────────────────────────────────────────────────────


def test_set_note_entities_writes_list_preserves_body_and_other_fm(tmp_path):
    """Backfill lane: set entities on an existing note; body + other frontmatter
    untouched; updated_at bumped."""
    path = save_note(
        "Body about wiki promotion.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        notes_dir=tmp_path,
        now=datetime(2026, 7, 9, 10, 0, tzinfo=timezone.utc),
    )
    row = set_note_entities(
        path.stem,
        ["wiki", "promotion", "derived claims"],
        notes_dir=tmp_path,
        now=datetime(2026, 7, 9, 11, 0, tzinfo=timezone.utc),
    )
    assert row is not None
    assert row.entities == ("wiki", "promotion", "derived claims")
    assert row.title == "T"
    assert "Body about wiki promotion." in row.body
    assert row.updated_at is not None
    assert row.updated_at.isoformat() == "2026-07-09T11:00:00+00:00"


def test_set_note_entities_caps_at_five(tmp_path):
    path = save_note(
        "Body.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        notes_dir=tmp_path,
    )
    row = set_note_entities(
        path.stem,
        ["a", "b", "c", "d", "e", "f", "g"],
        notes_dir=tmp_path,
    )
    assert row is not None
    assert row.entities == ("a", "b", "c", "d", "e")


def test_set_note_entities_dedupes_preserving_first(tmp_path):
    # Two dialog rows swapped to the same canonical name must collapse to one
    # entry — otherwise the note file carries duplicate hints and kp's
    # resolver processes the same name twice.
    path = save_note(
        "Body.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        notes_dir=tmp_path,
    )
    row = set_note_entities(
        path.stem,
        ["Agent Harness", "Agent Harness", "MCP"],
        notes_dir=tmp_path,
    )
    assert row is not None
    assert row.entities == ("Agent Harness", "MCP")


def test_save_note_dedupes_entities_symmetric_with_set_note_entities(tmp_path):
    """save_note (create path) must dedup + cap the same way set_note_entities
    (mutation path) does — otherwise agent-hallucinated duplicates land on
    disk on initial save, and the promote dialog renders duplicate rows."""
    from core.notes import save_note

    p = save_note(
        "Body.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        entities=["MCP", "MCP", "GPT-5", "MCP", "a", "b", "c"],
        notes_dir=tmp_path,
    )
    from core.notes import read_note

    n = read_note(p.stem, notes_dir=tmp_path)
    assert n is not None
    assert n.entities == ("MCP", "GPT-5", "a", "b", "c")


def test_set_note_entities_dedupes_then_caps(tmp_path):
    # Dedup runs before the 5-cap: 7 inputs with two dupes should yield 5
    # distinct entities, not 5 items still carrying dupes.
    path = save_note(
        "Body.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        notes_dir=tmp_path,
    )
    row = set_note_entities(
        path.stem,
        ["a", "b", "a", "c", "d", "e", "f"],
        notes_dir=tmp_path,
    )
    assert row is not None
    assert row.entities == ("a", "b", "c", "d", "e")


def test_set_note_entities_missing_note_returns_none(tmp_path):
    assert (
        set_note_entities("2026-01-01_nope-abcdef", ["x"], notes_dir=tmp_path) is None
    )


def test_set_note_entities_rejects_bad_note_id(tmp_path):
    with pytest.raises(ValueError, match="note_id must match"):
        set_note_entities("../etc/passwd", ["x"], notes_dir=tmp_path)


# ── note_id header field ─────────────────────────────────────────────────────


def _fm(path):
    head, _, _ = path.read_text(encoding="utf-8")[4:].partition("\n---\n")
    return yaml.safe_load(head)


def test_save_note_writes_note_id_equal_to_filename_stem(tmp_path):
    path = save_note("Body.", "My Note", "https://x/a", notes_dir=tmp_path)
    assert _fm(path)["note_id"] == path.stem


def test_note_whose_header_note_id_differs_from_stem_is_skipped(tmp_path, caplog):
    path = save_note("Body.", "My Note", "https://x/a", notes_dir=tmp_path)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(f"note_id: {path.stem}", "note_id: other"))

    assert read_note(path.stem, notes_dir=tmp_path) is None
    assert list_notes(notes_dir=tmp_path) == []
    assert "note_id" in caplog.text


def test_note_edits_keep_the_note_id_header(tmp_path):
    path = save_note("Body text.", "My Note", "https://x/a", notes_dir=tmp_path)
    set_note_promote(path.stem, True, notes_dir=tmp_path)
    set_note_entities(path.stem, ["Ent"], notes_dir=tmp_path)
    update_note_content(
        note_id=path.stem, old_str="Body", new_str="Edited", notes_dir=tmp_path
    )
    assert _fm(path)["note_id"] == path.stem
    assert read_note(path.stem, notes_dir=tmp_path) is not None


def test_note_without_note_id_header_still_reads(tmp_path):
    path = save_note("Body.", "My Note", "https://x/a", notes_dir=tmp_path)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(f"note_id: {path.stem}\n", ""))

    assert "note_id" not in _fm(path)
    assert read_note(path.stem, notes_dir=tmp_path).note_id == path.stem
    assert [n.note_id for n in list_notes(notes_dir=tmp_path)] == [path.stem]


# ── malformed headers ────────────────────────────────────────────────────────


def _corrupt_header(path, header):
    body = path.read_text(encoding="utf-8").split("\n---\n", 1)[1]
    path.write_text(f"---\n{header}\n---\n{body}", encoding="utf-8")


def test_note_with_invalid_yaml_header_is_skipped(tmp_path, caplog):
    good = save_note("Good.", "Good", "https://x/g", notes_dir=tmp_path)
    bad = save_note("Bad.", "Bad", "https://x/b", notes_dir=tmp_path)
    _corrupt_header(bad, "title: [unclosed")

    assert read_note(bad.stem, notes_dir=tmp_path) is None
    assert "skipping malformed note" in caplog.text
    caplog.clear()
    assert [n.note_id for n in list_notes(notes_dir=tmp_path)] == [good.stem]
    assert "skipping malformed note" in caplog.text


def test_note_whose_header_is_not_a_mapping_is_skipped(tmp_path, caplog):
    good = save_note("Good.", "Good", "https://x/g", notes_dir=tmp_path)
    bad = save_note("Bad.", "Bad", "https://x/b", notes_dir=tmp_path)
    _corrupt_header(bad, "- a\n- b")

    assert read_note(bad.stem, notes_dir=tmp_path) is None
    assert "skipping malformed note" in caplog.text
    caplog.clear()
    assert [n.note_id for n in list_notes(notes_dir=tmp_path)] == [good.stem]
    assert "skipping malformed note" in caplog.text


def test_note_with_a_wrong_type_field_is_skipped(tmp_path, caplog):
    good = save_note("Good.", "Good", "https://x/g", notes_dir=tmp_path)
    bad = save_note("Bad.", "Bad", "https://x/b", notes_dir=tmp_path)
    _corrupt_header(bad, f"note_id: {bad.stem}\nentities: 5")

    assert read_note(bad.stem, notes_dir=tmp_path) is None
    assert "skipping malformed note" in caplog.text
    caplog.clear()
    assert [n.note_id for n in list_notes(notes_dir=tmp_path)] == [good.stem]
    assert "skipping malformed note" in caplog.text


def test_note_with_an_empty_header_still_reads(tmp_path):
    path = save_note("Body.", "My Note", "https://x/a", notes_dir=tmp_path)
    path.write_text("---\n\n---\nBody.\n", encoding="utf-8")

    row = read_note(path.stem, notes_dir=tmp_path)
    assert row is not None and row.title == "" and row.body == "Body.\n"
    assert [n.note_id for n in list_notes(notes_dir=tmp_path)] == [path.stem]
