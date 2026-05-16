# Tests for the last_accessed_at engagement signal on contents rows.

import sqlite3
import time

from datetime import datetime, timedelta, timezone
from pathlib import Path

from knowledge.store import (
    ContentRow,
    get_content_by_id,
    get_contents,
    make_content_id,
    touch_content,
    upsert_content_result,
)


def _seed_row(db: Path, content_id: str, *, url: str = "https://example.com/a") -> None:
    upsert_content_result(
        content_id=content_id,
        source_key="web",
        title="Example",
        content_md="content",
        scrape_status="full",
        url=url,
        db_path=db,
    )


def _set_timestamps(
    db: Path,
    content_id: str,
    *,
    stored_at: datetime,
    last_accessed_at: datetime,
) -> None:
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE contents SET stored_at = ?, last_accessed_at = ? WHERE content_id = ?",
            (
                stored_at.isoformat().replace("+00:00", "Z"),
                last_accessed_at.isoformat().replace("+00:00", "Z"),
                content_id,
            ),
        )


def test_content_row_has_last_accessed_at_field() -> None:
    row = ContentRow(
        content_id="web::https://example.com/a",
        newsletter_id=None,
        source_key="web",
        content_origin="user",
        content_date=None,
        title="Example",
        author="",
        url="https://example.com/a",
        content_md="content",
        last_accessed_at=datetime.now(tz=timezone.utc),
    )
    assert isinstance(row.last_accessed_at, datetime)


def test_fresh_install_has_last_accessed_at_column(tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    _seed_row(db, make_content_id("web", "https://example.com/a"))

    with sqlite3.connect(db) as conn:
        cols = {row[1]: row for row in conn.execute("PRAGMA table_info(contents)")}

    assert "last_accessed_at" in cols
    assert cols["last_accessed_at"][3] == 1


def test_touch_content_sets_last_accessed_at(tmp_path: Path) -> None:
    db = tmp_path / "touch.db"
    content_id = make_content_id("web", "https://example.com/touch")
    _seed_row(db, content_id, url="https://example.com/touch")
    _set_timestamps(
        db,
        content_id,
        stored_at=datetime.now(tz=timezone.utc) - timedelta(days=2),
        last_accessed_at=datetime.now(tz=timezone.utc) - timedelta(days=2),
    )

    before = datetime.now(tz=timezone.utc)
    touch_content(content_id, db_path=db)
    after = datetime.now(tz=timezone.utc)

    row = get_content_by_id(content_id, db_path=db)
    assert row is not None
    assert row.last_accessed_at is not None
    assert before - timedelta(seconds=1) <= row.last_accessed_at <= after


def test_touch_content_unknown_id_is_noop(tmp_path: Path) -> None:
    db = tmp_path / "touch-noop.db"
    touch_content("missing", db_path=db)


def test_upsert_sets_last_accessed_at_on_insert(tmp_path: Path) -> None:
    db = tmp_path / "insert.db"
    content_id = make_content_id("web", "https://example.com/insert")

    upsert_content_result(
        content_id=content_id,
        source_key="web",
        title="Insert",
        content_md="content",
        scrape_status="full",
        url="https://example.com/insert",
        db_path=db,
    )

    row = get_content_by_id(content_id, db_path=db)
    assert row is not None
    assert row.last_accessed_at is not None


def test_upsert_bumps_last_accessed_at_on_update(tmp_path: Path) -> None:
    db = tmp_path / "update.db"
    content_id = make_content_id("web", "https://example.com/update")

    upsert_content_result(
        content_id=content_id,
        source_key="web",
        title="Update",
        content_md="v1",
        scrape_status="partial",
        url="https://example.com/update",
        db_path=db,
    )
    first = get_content_by_id(content_id, db_path=db)
    assert first is not None
    assert first.last_accessed_at is not None

    time.sleep(1.05)

    upsert_content_result(
        content_id=content_id,
        source_key="web",
        title="Update",
        content_md="v2",
        scrape_status="full",
        url="https://example.com/update",
        db_path=db,
    )
    second = get_content_by_id(content_id, db_path=db)
    assert second is not None
    assert second.last_accessed_at is not None
    assert second.last_accessed_at > first.last_accessed_at


def test_get_contents_includes_row_with_old_stored_at_but_recent_touch(
    tmp_path: Path,
) -> None:
    db = tmp_path / "recent-touch.db"
    content_id = make_content_id("web", "https://example.com/recent-touch")
    _seed_row(db, content_id, url="https://example.com/recent-touch")
    old = datetime.now(tz=timezone.utc) - timedelta(days=2)
    _set_timestamps(db, content_id, stored_at=old, last_accessed_at=old)

    today = datetime.now(tz=timezone.utc).date()

    assert get_contents(since=today, db_path=db) == []

    touch_content(content_id, db_path=db)

    rows = get_contents(since=today, db_path=db)
    assert [row.content_id for row in rows] == [content_id]


def test_get_contents_excludes_row_with_old_stored_at_and_no_touch(
    tmp_path: Path,
) -> None:
    db = tmp_path / "old-no-touch.db"
    content_id = make_content_id("web", "https://example.com/old-no-touch")
    _seed_row(db, content_id, url="https://example.com/old-no-touch")
    old = datetime.now(tz=timezone.utc) - timedelta(days=2)
    _set_timestamps(db, content_id, stored_at=old, last_accessed_at=old)

    today = datetime.now(tz=timezone.utc).date()

    assert get_contents(since=today, db_path=db) == []


def test_get_contents_includes_row_stored_today(tmp_path: Path) -> None:
    db = tmp_path / "stored-today.db"
    content_id = make_content_id("web", "https://example.com/stored-today")
    _seed_row(db, content_id, url="https://example.com/stored-today")

    rows = get_contents(since=datetime.now(tz=timezone.utc).date(), db_path=db)
    assert [row.content_id for row in rows] == [content_id]
