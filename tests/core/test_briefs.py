# tests/core/test_briefs.py
"""core.briefs — file-based brief substrate (mirror of core.notes)."""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest

from core.briefs import (
    BriefRow,
    count_briefs,
    list_briefs,
    read_brief,
    save_brief,
    update_brief,
)


def _save(briefs_dir: Path, **overrides) -> BriefRow:
    payload: dict = dict(
        title="Vincent Chen eval framework",
        question="How does Vincent Chen frame eval rubric design?",
        body="# Vincent Chen eval\n\nBody markdown.",
        content_ids=["c_abc123", "c_def456"],
        opening_moves=["Read packages/mcp/README.md"],
        related_artifacts=None,
        briefs_dir=briefs_dir,
    )
    payload.update(overrides)
    return save_brief(**payload)


# ── save_brief ───────────────────────────────────────────────────────────────


def test_save_brief_writes_file(tmp_path: Path) -> None:
    row = _save(tmp_path)
    assert row.path.exists()
    assert row.path.parent == tmp_path
    assert row.path.suffix == ".md"


def test_save_brief_filename_includes_date_and_slug(tmp_path: Path) -> None:
    row = _save(tmp_path)
    name = row.path.name
    # UTC, matching `save_brief`'s own clock. Asserting the local date here made
    # this test fail for the hour each night when the two dates disagree.
    assert name.startswith(datetime.now(tz=timezone.utc).date().isoformat())
    assert name.endswith(".md")
    assert row.slug in name


def test_save_brief_generates_uuid_v7(tmp_path: Path) -> None:
    row = _save(tmp_path)
    parsed = UUID(row.brief_id)
    assert parsed.version == 7


def test_save_brief_status_defaults_to_drafted(tmp_path: Path) -> None:
    row = _save(tmp_path)
    assert row.status == "drafted"


def test_save_brief_slug_derived_from_question(tmp_path: Path) -> None:
    row = _save(tmp_path, question="How does Vincent Chen frame eval rubrics?")
    # First 6 content words + brief_id suffix.
    assert row.slug.startswith("how-does-vincent-chen-frame-eval")
    assert row.brief_id[:8] in row.slug


def test_save_brief_slug_strips_accents(tmp_path: Path) -> None:
    """NFKD-normalise accented Latin so slugs read cleanly."""
    row = _save(tmp_path, question="Comment évaluer les modèles français")
    assert row.slug.startswith("comment-evaluer-les-modeles-francais")


def test_save_brief_slug_preserves_cjk(tmp_path: Path) -> None:
    """CJK questions must produce a meaningful slug rather than collapsing
    to the 'brief-<id8>' fallback."""
    row = _save(tmp_path, question="如何理解概念框架")
    # Unicode word match keeps the CJK chars; fallback 'brief-' is the failure case.
    assert "如何理解概念框架" in row.slug
    assert not row.slug.startswith("brief-")


def test_save_brief_returns_populated_row(tmp_path: Path) -> None:
    row = _save(tmp_path)
    assert row.title == "Vincent Chen eval framework"
    assert row.question == "How does Vincent Chen frame eval rubric design?"
    assert row.content_ids == ["c_abc123", "c_def456"]
    assert row.opening_moves == ["Read packages/mcp/README.md"]
    assert row.body.startswith("# Vincent Chen eval")
    assert row.drafted_at.tzinfo is not None


def test_save_brief_file_contains_yaml_frontmatter_and_body(tmp_path: Path) -> None:
    row = _save(tmp_path)
    text = row.path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    head, _, tail = text[4:].partition("\n---\n")
    assert "brief_id:" in head
    assert "title: Vincent Chen eval framework" in head
    assert tail.lstrip().startswith("# Vincent Chen eval")


def test_save_brief_atomic_replace_on_partial_write_failure(
    tmp_path: Path,
) -> None:
    """Failed os.replace must NOT leave a half-written brief at the final path."""
    with patch("core.briefs.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            _save(tmp_path)
    assert list(tmp_path.glob("*.md")) == []


# ── read_brief ───────────────────────────────────────────────────────────────


def test_read_brief_round_trips(tmp_path: Path) -> None:
    saved = _save(tmp_path)
    read = read_brief(saved.brief_id, briefs_dir=tmp_path)
    assert read is not None
    assert read.brief_id == saved.brief_id
    assert read.title == saved.title
    assert read.question == saved.question
    assert read.content_ids == saved.content_ids
    assert read.opening_moves == saved.opening_moves
    assert read.body.startswith("# Vincent Chen eval")
    assert read.status == "drafted"
    assert read.drafted_at == saved.drafted_at


def test_read_brief_unknown_id_returns_none(tmp_path: Path) -> None:
    assert (
        read_brief("018f0000-0000-7000-0000-000000000000", briefs_dir=tmp_path) is None
    )


# ── list_briefs ──────────────────────────────────────────────────────────────


def test_list_briefs_newest_first(tmp_path: Path) -> None:
    a = _save(tmp_path, title="A", question="how A?")
    b = _save(tmp_path, title="B", question="how B?")
    rows = list_briefs(briefs_dir=tmp_path)
    assert [r.brief_id for r in rows] == [b.brief_id, a.brief_id]


def test_list_briefs_filter_by_status(tmp_path: Path) -> None:
    _save(tmp_path, title="A", question="how A?")
    b = _save(tmp_path, title="B", question="how B?")
    # Manually rewrite b to status=done.
    text = b.path.read_text(encoding="utf-8")
    b.path.write_text(text.replace("status: drafted", "status: done"))
    rows = list_briefs(status="done", briefs_dir=tmp_path)
    assert [r.brief_id for r in rows] == [b.brief_id]


def test_list_briefs_filter_by_content_id(tmp_path: Path) -> None:
    a = _save(tmp_path, title="A", question="how A?", content_ids=["x", "y"])
    b = _save(tmp_path, title="B", question="how B?", content_ids=["y", "z"])
    _ = _save(tmp_path, title="C", question="how C?", content_ids=["q"])
    rows = list_briefs(content_id="y", briefs_dir=tmp_path)
    assert {r.brief_id for r in rows} == {a.brief_id, b.brief_id}


def test_list_briefs_limit(tmp_path: Path) -> None:
    for i in range(5):
        _save(tmp_path, title=f"T{i}", question=f"q{i}?")
    rows = list_briefs(limit=2, briefs_dir=tmp_path)
    assert len(rows) == 2


def test_list_briefs_empty_dir(tmp_path: Path) -> None:
    assert list_briefs(briefs_dir=tmp_path) == []


# ── update_brief ─────────────────────────────────────────────────────────────


def test_update_brief_happy_path_changes_title(tmp_path: Path) -> None:
    saved = _save(tmp_path)
    updated = update_brief(saved.brief_id, title="Revised title", briefs_dir=tmp_path)
    assert updated is not None
    assert updated.title == "Revised title"
    assert updated.question == saved.question
    assert updated.body == saved.body
    # Re-read from disk to confirm the patch persisted.
    fresh = read_brief(saved.brief_id, briefs_dir=tmp_path)
    assert fresh is not None
    assert fresh.title == "Revised title"


def test_update_brief_unknown_id_returns_none(tmp_path: Path) -> None:
    _save(tmp_path)
    result = update_brief(
        "018f0000-0000-7000-0000-000000000000",
        title="never written",
        briefs_dir=tmp_path,
    )
    assert result is None


def test_update_brief_rejects_invalid_status(tmp_path: Path) -> None:
    saved = _save(tmp_path)
    with pytest.raises(ValueError, match="status"):
        update_brief(saved.brief_id, status="bogus", briefs_dir=tmp_path)
    # File untouched.
    fresh = read_brief(saved.brief_id, briefs_dir=tmp_path)
    assert fresh is not None
    assert fresh.status == "drafted"


def test_update_brief_rejects_empty_body(tmp_path: Path) -> None:
    saved = _save(tmp_path)
    with pytest.raises(ValueError, match="body"):
        update_brief(saved.brief_id, body="", briefs_dir=tmp_path)


def test_update_brief_rejects_empty_title(tmp_path: Path) -> None:
    saved = _save(tmp_path)
    with pytest.raises(ValueError, match="title"):
        update_brief(saved.brief_id, title="   ", briefs_dir=tmp_path)


def test_update_brief_rejects_empty_question(tmp_path: Path) -> None:
    saved = _save(tmp_path)
    with pytest.raises(ValueError, match="question"):
        update_brief(saved.brief_id, question="", briefs_dir=tmp_path)


def test_update_brief_temp_file_cleanup_on_failure(tmp_path: Path) -> None:
    """`os.replace` is OS-level atomic and untestable; verify the testable
    case — temp-file cleanup on replace failure, original file intact."""
    saved = _save(tmp_path)
    original_text = saved.path.read_text(encoding="utf-8")
    with patch("core.briefs.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            update_brief(saved.brief_id, title="never persists", briefs_dir=tmp_path)
    # Original file unchanged.
    assert saved.path.read_text(encoding="utf-8") == original_text
    # No leftover temp file.
    assert [p.name for p in tmp_path.glob(".tmp_*.tmp")] == []


def test_update_brief_partial_keeps_other_fields(tmp_path: Path) -> None:
    """Patching status alone must leave all other fields intact AND must
    distinguish 'not patched' from 'patched to None' for opening_moves."""
    saved = _save(tmp_path)
    updated = update_brief(saved.brief_id, status="done", briefs_dir=tmp_path)
    assert updated is not None
    assert updated.status == "done"
    assert updated.title == saved.title
    assert updated.question == saved.question
    assert updated.body == saved.body
    assert updated.content_ids == saved.content_ids
    assert updated.opening_moves == saved.opening_moves

    # Now patch opening_moves explicitly to None — must clear the field.
    cleared = update_brief(saved.brief_id, opening_moves=None, briefs_dir=tmp_path)
    assert cleared is not None
    assert cleared.opening_moves is None
    # Status from previous patch must persist.
    assert cleared.status == "done"


def test_list_briefs_survives_tz_naive_drafted_at(tmp_path: Path) -> None:
    """A brief whose hand-edited drafted_at lacks a timezone must not crash the
    whole listing — _row_from normalises naive datetimes to UTC."""
    _save(tmp_path)
    bad = tmp_path / "2026-06-19_naive.md"
    bad.write_text(
        "---\n"
        "brief_id: 019ee000-0000-7000-0000-000000000001\n"
        "slug: naive\n"
        "title: naive\n"
        "status: drafted\n"
        "question: q\n"
        "content_ids: []\n"
        "drafted_at: '2026-06-19T12:00:00'\n"
        "---\n"
        "body\n"
    )
    rows = list_briefs(briefs_dir=tmp_path)
    assert len(rows) == 2
    rows_with_since = list_briefs(since="2026-06-18", briefs_dir=tmp_path)
    assert len(rows_with_since) == 2


# ── session_id provenance ────────────────────────────────────────────────────


def test_save_brief_carries_session_id(tmp_path: Path) -> None:
    """save_brief(session_id=...) round-trips through read_brief."""
    saved = _save(tmp_path, session_id="s1")
    read = read_brief(saved.brief_id, briefs_dir=tmp_path)
    assert read is not None
    assert read.session_id == "s1"


def test_update_brief_preserves_session_id(tmp_path: Path) -> None:
    """A status patch leaves the original session_id intact."""
    saved = _save(tmp_path, session_id="s1")
    update_brief(saved.brief_id, status="done", briefs_dir=tmp_path)
    fresh = read_brief(saved.brief_id, briefs_dir=tmp_path)
    assert fresh is not None
    assert fresh.session_id == "s1"


def test_read_brief_missing_session_id_is_none(tmp_path: Path) -> None:
    """Back-compat: a brief written without session_id reads back None."""
    saved = _save(tmp_path)
    read = read_brief(saved.brief_id, briefs_dir=tmp_path)
    assert read is not None
    assert read.session_id is None


# ── malformed headers ────────────────────────────────────────────────────────


def _write_brief(briefs_dir: Path, name: str, header: str) -> None:
    (briefs_dir / name).write_text(f"---\n{header}\n---\nbody\n", encoding="utf-8")


def test_brief_with_invalid_yaml_header_is_skipped(tmp_path: Path, caplog) -> None:
    good = _save(tmp_path)
    _write_brief(tmp_path, "2026-06-19_bad.md", "title: [unclosed")

    assert [r.brief_id for r in list_briefs(briefs_dir=tmp_path)] == [good.brief_id]
    assert "skipping malformed brief" in caplog.text


def test_brief_whose_header_is_not_a_mapping_is_skipped(tmp_path: Path, caplog) -> None:
    good = _save(tmp_path)
    _write_brief(tmp_path, "2026-06-19_list.md", "- a\n- b")

    assert [r.brief_id for r in list_briefs(briefs_dir=tmp_path)] == [good.brief_id]
    assert "skipping malformed brief" in caplog.text


def test_brief_with_a_wrong_type_field_is_skipped(tmp_path: Path, caplog) -> None:
    good = _save(tmp_path)
    _write_brief(
        tmp_path,
        "2026-06-19_typed.md",
        "brief_id: 019ee000-0000-7000-0000-000000000003\n"
        "slug: typed\n"
        "title: typed\n"
        "status: drafted\n"
        "question: q\n"
        "content_ids: 5\n"
        "drafted_at: '2026-06-19T10:00:00+00:00'",
    )

    assert [r.brief_id for r in list_briefs(briefs_dir=tmp_path)] == [good.brief_id]
    assert count_briefs(briefs_dir=tmp_path) == 1
    assert "skipping malformed brief" in caplog.text


def test_brief_with_a_date_only_drafted_at_is_midnight_utc(tmp_path: Path) -> None:
    _save(tmp_path)
    _write_brief(
        tmp_path,
        "2026-06-19_dated.md",
        "brief_id: 019ee000-0000-7000-0000-000000000002\n"
        "slug: dated\n"
        "title: dated\n"
        "status: drafted\n"
        "question: q\n"
        "content_ids: []\n"
        "drafted_at: 2026-06-19",
    )

    dated = next(r for r in list_briefs(briefs_dir=tmp_path) if r.slug == "dated")
    assert dated.drafted_at == datetime(2026, 6, 19, tzinfo=timezone.utc)
    since = list_briefs(since="2026-06-19", briefs_dir=tmp_path)
    assert "dated" in [r.slug for r in since]
    assert "dated" not in [
        r.slug for r in list_briefs(since="2026-06-20", briefs_dir=tmp_path)
    ]


def test_brief_whose_drafted_at_is_not_a_date_is_skipped(tmp_path: Path) -> None:
    good = _save(tmp_path)
    _write_brief(
        tmp_path,
        "2026-06-19_number.md",
        "brief_id: 019ee000-0000-7000-0000-000000000003\n"
        "slug: number\ntitle: number\nstatus: drafted\nquestion: q\n"
        "content_ids: []\ndrafted_at: 5",
    )

    assert [r.brief_id for r in list_briefs(briefs_dir=tmp_path)] == [good.brief_id]
