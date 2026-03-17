# tests/knowledge/test_raw_store.py
# Tests for the unified store — content functions.

from datetime import date
from pathlib import Path

import pytest

from knowledge.store import (
    get_content_by_id,
    get_contents,
    is_processed,
    make_content_id,
    mark_processed,
    set_vector_status,
    upsert_content,
    upsert_newsletter,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


def _make_newsletter(
    db: Path, source_key: str = "medium", nd: date | None = date(2026, 2, 28)
) -> int:
    """Helper to create a newsletter record and return its id."""
    return upsert_newsletter(
        source_key=source_key,
        newsletter_date=nd,
        subject="Test Newsletter",
        content_md="",
        db_path=db,
    )


def test_upsert_and_retrieve(db: Path) -> None:
    nl_id = _make_newsletter(db)
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/article/foo"),
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="Foo Article",
        author="Alice",
        url="https://medium.com/article/foo",
        content_md="# Foo\n\nContent here.",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert len(rows) == 1
    assert rows[0].url == "https://medium.com/article/foo"
    assert rows[0].title == "Foo Article"
    assert rows[0].author == "Alice"
    assert rows[0].content_date == date(2026, 2, 28)
    assert "Content here" in rows[0].content_md


def test_upsert_is_idempotent(db: Path) -> None:
    nl_id = _make_newsletter(db)
    for _ in range(3):
        upsert_content(
            content_id=make_content_id("medium", "https://medium.com/article/bar"),
            newsletter_id=nl_id,
            source_key="medium",
            content_date=None,
            title="Bar",
            author="Bob",
            url="https://medium.com/article/bar",
            content_md="Updated",
            db_path=db,
        )
    rows = get_contents(db_path=db)
    assert len(rows) == 1
    assert rows[0].content_md == "Updated"


def test_upsert_updates_fields(db: Path) -> None:
    nl_id = _make_newsletter(db)
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/u"),
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 1, 1),
        title="Old Title",
        content_md="v1",
        db_path=db,
    )
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/u"),
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 1, 1),
        title="New Title",
        content_md="v2",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert rows[0].title == "New Title"
    assert rows[0].content_md == "v2"


def test_scrape_log_not_processed(db: Path) -> None:
    assert not is_processed("msg-001", "medium", db_path=db)


def test_scrape_log_mark_and_check(db: Path) -> None:
    mark_processed("msg-001", "medium", db_path=db)
    assert is_processed("msg-001", "medium", db_path=db)
    assert not is_processed("msg-002", "medium", db_path=db)


def test_scrape_log_mark_idempotent(db: Path) -> None:
    mark_processed("msg-dup", "medium", db_path=db)
    mark_processed("msg-dup", "medium", db_path=db)  # should not raise
    assert is_processed("msg-dup", "medium", db_path=db)


def test_get_contents_since_filter(db: Path) -> None:
    nl_id1 = _make_newsletter(db, nd=date(2025, 12, 1))
    nl_id2 = _make_newsletter(db, nd=date(2026, 2, 28))
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/old"),
        newsletter_id=nl_id1,
        source_key="medium",
        content_date=date(2025, 12, 1),
        title="Old",
        content_md="old",
        url="https://medium.com/old",
        db_path=db,
    )
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/new"),
        newsletter_id=nl_id2,
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="New",
        content_md="new",
        url="https://medium.com/new",
        db_path=db,
    )

    rows = get_contents(since=date(2026, 1, 1), db_path=db)
    assert len(rows) == 1
    assert rows[0].url == "https://medium.com/new"


def test_get_contents_no_filter(db: Path) -> None:
    nl_id1 = _make_newsletter(db, nd=date(2026, 1, 1))
    nl_id2 = _make_newsletter(db, nd=date(2026, 2, 1))
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/a"),
        newsletter_id=nl_id1,
        source_key="medium",
        content_date=date(2026, 1, 1),
        title="A",
        content_md="a",
        db_path=db,
    )
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/b"),
        newsletter_id=nl_id2,
        source_key="medium",
        content_date=date(2026, 2, 1),
        title="B",
        content_md="b",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert len(rows) == 2


def test_none_content_date(db: Path) -> None:
    nl_id = _make_newsletter(db)
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/nodatearticle"),
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="No Date",
        content_md="content",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert rows[0].content_date is None


def test_default_vector_status_is_pending(db: Path) -> None:
    nl_id = _make_newsletter(db)
    upsert_content(
        content_id=make_content_id("medium", "https://medium.com/a"),
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="A",
        content_md="content",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert rows[0].vector_status == "pending"


def test_set_vector_status(db: Path) -> None:
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/a")
    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="A",
        content_md="content",
        db_path=db,
    )
    set_vector_status(cid, "indexed", db_path=db)
    rows = get_contents(db_path=db)
    assert rows[0].vector_status == "indexed"


def test_upsert_preserves_vector_status(db: Path) -> None:
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/a")
    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="A",
        content_md="v1",
        db_path=db,
    )
    set_vector_status(cid, "indexed", db_path=db)
    # Re-fetch should NOT reset vector_status back to 'pending'
    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="A",
        content_md="v2",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert rows[0].vector_status == "indexed"


def test_stub_upsert_does_not_overwrite_content_md(db: Path) -> None:
    """Simulates fetch_newsletter re-upserting a stub over already-scraped content."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/scraped")

    # First: fetch_and_cache stores full content
    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="Scraped Article",
        author="Alice",
        content_md="# Full article content\n\nLong body here.",
        scrape_status="full",
        db_path=db,
    )

    # Second: listing stub re-upsert with empty content_md and pending status
    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="Scraped Article",
        author="Alice",
        content_md="",
        scrape_status="pending",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.content_md == "# Full article content\n\nLong body here."
    assert row.scrape_status == "full"


def test_longer_content_md_wins_on_upsert(db: Path) -> None:
    """A re-fetch with more content should replace the existing."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/grow")

    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="Article",
        content_md="Short version",
        scrape_status="partial",
        db_path=db,
    )
    upsert_content(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="Article",
        content_md="Much longer full version of the article content",
        scrape_status="full",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.content_md == "Much longer full version of the article content"
    assert row.scrape_status == "full"


def test_scrape_status_not_downgraded_to_pending(db: Path) -> None:
    """scrape_status should not regress from full/partial back to pending."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/status")

    for status in ("full", "partial"):
        upsert_content(
            content_id=cid,
            newsletter_id=nl_id,
            source_key="medium",
            content_date=date(2026, 2, 28),
            title="Article",
            content_md="content",
            scrape_status=status,
            db_path=db,
        )
        upsert_content(
            content_id=cid,
            newsletter_id=nl_id,
            source_key="medium",
            content_date=date(2026, 2, 28),
            title="Article",
            content_md="",
            scrape_status="pending",
            db_path=db,
        )
        row = get_content_by_id(cid, db_path=db)
        assert row is not None
        assert row.scrape_status == status


def test_get_contents_by_vector_status(db: Path) -> None:
    nl_id = _make_newsletter(db)
    cid_a = make_content_id("medium", "https://medium.com/a")
    cid_b = make_content_id("medium", "https://medium.com/b")
    upsert_content(
        content_id=cid_a,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="A",
        content_md="content",
        url="https://medium.com/a",
        db_path=db,
    )
    upsert_content(
        content_id=cid_b,
        newsletter_id=nl_id,
        source_key="medium",
        content_date=None,
        title="B",
        content_md="content",
        url="https://medium.com/b",
        db_path=db,
    )
    set_vector_status(cid_a, "indexed", db_path=db)

    pending = get_contents(vector_status="pending", db_path=db)
    indexed = get_contents(vector_status="indexed", db_path=db)

    assert len(pending) == 1
    assert pending[0].url == "https://medium.com/b"
    assert len(indexed) == 1
    assert indexed[0].url == "https://medium.com/a"
