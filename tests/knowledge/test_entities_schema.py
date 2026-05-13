# Verifies the entities table schema + contents.entity_status column land
# cleanly on a fresh DB, and that the schema's invariants hold.
# Write path lives in knowledge-pipeline — these tests only cover what
# newsletter-assistant owns.

import sqlite3

from datetime import date
from pathlib import Path

import pytest

from knowledge.store import (
    get_content_by_id,
    make_content_id,
    upsert_content_stub,
    upsert_newsletter,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


def _table_columns(db: Path, table: str) -> set[str]:
    conn = sqlite3.connect(db)
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def _table_exists(db: Path, table: str) -> bool:
    conn = sqlite3.connect(db)
    try:
        return bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
        )
    finally:
        conn.close()


def test_fresh_db_has_entities_table(db: Path) -> None:
    # Trigger DDL via any store call
    upsert_newsletter(
        source_key="medium",
        newsletter_date=date(2026, 2, 28),
        subject="x",
        content_md="",
        db_path=db,
    )
    assert _table_exists(db, "entities")
    cols = _table_columns(db, "entities")
    assert cols == {"id", "name", "content_id", "mentioned_at"}


def test_fresh_db_has_entity_status_column(db: Path) -> None:
    upsert_newsletter(
        source_key="medium",
        newsletter_date=date(2026, 2, 28),
        subject="x",
        content_md="",
        db_path=db,
    )
    cols = _table_columns(db, "contents")
    assert "entity_status" in cols


def test_new_content_defaults_to_pending_entity_status(db: Path) -> None:
    nl_id = upsert_newsletter(
        source_key="medium",
        newsletter_date=date(2026, 2, 28),
        subject="x",
        content_md="",
        db_path=db,
    )
    cid = make_content_id("medium", "https://medium.com/article/foo")
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="t",
        author="a",
        url="https://medium.com/article/foo",
        db_path=db,
    )
    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.entity_status == "pending"


def test_entities_unique_constraint_on_name_content_id(db: Path) -> None:
    nl_id = upsert_newsletter(
        source_key="medium",
        newsletter_date=date(2026, 2, 28),
        subject="x",
        content_md="",
        db_path=db,
    )
    cid = make_content_id("medium", "https://medium.com/article/foo")
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="t",
        author="a",
        url="https://medium.com/article/foo",
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO entities (name, content_id) VALUES (?, ?)", ("andrej", cid)
        )
        conn.commit()
        # Same (name, content_id) — second insert should fail
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO entities (name, content_id) VALUES (?, ?)",
                ("andrej", cid),
            )
            conn.commit()
    finally:
        conn.close()


def test_entities_cascade_on_content_delete(db: Path) -> None:
    nl_id = upsert_newsletter(
        source_key="medium",
        newsletter_date=date(2026, 2, 28),
        subject="x",
        content_md="",
        db_path=db,
    )
    cid = make_content_id("medium", "https://medium.com/article/foo")
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="t",
        author="a",
        url="https://medium.com/article/foo",
        db_path=db,
    )

    conn = sqlite3.connect(db)
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executemany(
            "INSERT INTO entities (name, content_id) VALUES (?, ?)",
            [("andrej karpathy", cid), ("rag", cid)],
        )
        conn.commit()
        # Sanity: rows exist
        before = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        assert before == 2
        # Cascade on content delete
        conn.execute("DELETE FROM contents WHERE content_id = ?", (cid,))
        conn.commit()
        after = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        assert after == 0
    finally:
        conn.close()
