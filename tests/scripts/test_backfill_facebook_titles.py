"""Tests for the one-off Facebook title backfill script.

Verifies the cohort predicate: only FB rows whose contents.title equals
contents.author AND that have a currently-valid topic_attrs.title row get
updated. Everything else is left alone.
"""

from datetime import date
from pathlib import Path

import pytest

from knowledge.store import (
    apply_topic_diff,
    get_content_by_id,
    make_content_id,
    upsert_content_result,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


def _make_fb_row(db: Path, cid_url: str, title: str, author: str) -> str:
    cid = make_content_id("facebook", cid_url)
    upsert_content_result(
        content_id=cid,
        source_key="facebook",
        content_md="body",
        scrape_status="full",
        title=title,
        author=author,
        url=cid_url,
        db_path=db,
    )
    return cid


def test_backfill_updates_only_fb_rows_with_title_equal_author(db: Path) -> None:
    """Three rows; only the FB row with title==author + a topic_attrs.title
    gets updated. The other two stay untouched."""
    from scripts.backfill_facebook_titles import run

    # Target row: FB, title==author, has topic_attrs.title → SHOULD update.
    fb_target = _make_fb_row(
        db, "https://facebook.com/post/pfbid_a", "Poster A", "Poster A"
    )
    apply_topic_diff(
        fb_target,
        {"title": "Real Extracted Title A"},
        generator_version="v4",
        db_path=db,
    )

    # Untouched #1: FB, but title != author (already overwritten by some
    # earlier propagation) → SHOULD NOT update.
    fb_already_fixed = _make_fb_row(
        db, "https://facebook.com/post/pfbid_b", "Already Fixed", "Poster B"
    )
    apply_topic_diff(
        fb_already_fixed,
        {"title": "Different Title B"},
        generator_version="v4",
        db_path=db,
    )

    # Untouched #2: non-FB source, title==author (legitimate people-centric
    # case) → SHOULD NOT update. Predicate is source-scoped.
    cid_other = make_content_id("medium", "https://medium.com/x")
    upsert_content_result(
        content_id=cid_other,
        source_key="medium",
        content_md="body",
        scrape_status="full",
        title="Jane Smith",
        author="Jane Smith",
        url="https://medium.com/x",
        content_date=date(2026, 1, 1),
        db_path=db,
    )
    apply_topic_diff(
        cid_other,
        {"title": "Some Real Article Title"},
        generator_version="v4",
        db_path=db,
    )
    # apply_topic_diff itself propagates title to contents — reset to simulate
    # legacy data where propagation didn't run at write-time.
    import sqlite3

    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE contents SET title = 'Jane Smith' WHERE content_id = ?",
            (cid_other,),
        )
    # Same for fb_already_fixed — reset to its post-write state.
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE contents SET title = 'Already Fixed' WHERE content_id = ?",
            (fb_already_fixed,),
        )

    run(apply=True, db_path=db)

    target_row = get_content_by_id(fb_target, db_path=db)
    fixed_row = get_content_by_id(fb_already_fixed, db_path=db)
    other_row = get_content_by_id(cid_other, db_path=db)
    assert target_row is not None and fixed_row is not None and other_row is not None
    assert target_row.title == "Real Extracted Title A"
    assert fixed_row.title == "Already Fixed"
    assert other_row.title == "Jane Smith"


def test_backfill_dry_run_does_not_write(db: Path) -> None:
    from scripts.backfill_facebook_titles import run

    cid = _make_fb_row(db, "https://facebook.com/post/pfbid_a", "Poster", "Poster")
    apply_topic_diff(cid, {"title": "Real Title"}, generator_version="v4", db_path=db)
    # Reset contents.title to simulate the legacy state before propagation existed.
    import sqlite3

    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE contents SET title = 'Poster' WHERE content_id = ?", (cid,)
        )

    run(apply=False, db_path=db)

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Poster"  # untouched by dry-run
