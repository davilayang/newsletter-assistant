# tests/knowledge/test_corpus.py
# Tests for the unified store — content functions.

import sqlite3

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from knowledge.store import (
    delete_content,
    get_content_by_id,
    get_contents,
    make_content_id,
    set_vector_status,
    update_content_metadata,
    upsert_content_result,
    touch_content,
    upsert_content_stub,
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


# ---------------------------------------------------------------------------
# upsert_content_stub
# ---------------------------------------------------------------------------


def test_stub_creates_pending_row(db: Path) -> None:
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/foo")
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Foo Article",
        author="Alice",
        url="https://medium.com/article/foo",
        content_date=date(2026, 2, 28),
        db_path=db,
    )
    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Foo Article"
    assert row.author == "Alice"
    assert row.content_md == ""
    assert row.scrape_status == "pending"
    assert row.content_date == date(2026, 2, 28)


def test_stub_is_idempotent(db: Path) -> None:
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/bar")
    for _ in range(3):
        upsert_content_stub(
            content_id=cid,
            newsletter_id=nl_id,
            source_key="medium",
            title="Bar",
            author="Bob",
            db_path=db,
        )
    rows = get_contents(db_path=db)
    assert len(rows) == 1


def test_stub_does_not_overwrite_scraped_content(db: Path) -> None:
    """Stub re-upsert must not touch content_md or scrape_status."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/scraped")

    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="# Full article content\n\nLong body here.",
        scrape_status="full",
        newsletter_id=nl_id,
        content_date=date(2026, 2, 28),
        title="Scraped Article",
        author="Alice",
        db_path=db,
    )

    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Scraped Article",
        author="Alice",
        content_date=date(2026, 2, 28),
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.content_md == "# Full article content\n\nLong body here."
    assert row.scrape_status == "full"


def test_stub_updates_metadata_on_conflict(db: Path) -> None:
    """Stub should refresh title/author even on existing rows."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/meta")

    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Old Title",
        author="Old Author",
        db_path=db,
    )
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="New Title",
        author="New Author",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "New Title"
    assert row.author == "New Author"


def test_stub_preserves_title_when_empty(db: Path) -> None:
    """Stub with empty title should not blank existing title."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/keep-title")

    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Good Title",
        db_path=db,
    )
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Good Title"


def test_stub_bumps_last_accessed_at_on_conflict(db: Path) -> None:
    """Re-seeing a listing item should count as engagement."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/reseen")

    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Seen Once",
        db_path=db,
    )
    first = get_content_by_id(cid, db_path=db)
    assert first is not None

    import time

    time.sleep(1.05)

    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Seen Again",
        db_path=db,
    )
    second = get_content_by_id(cid, db_path=db)
    assert second is not None
    assert second.last_accessed_at > first.last_accessed_at
    assert second.scrape_status == "pending"


# ---------------------------------------------------------------------------
# upsert_content_result
# ---------------------------------------------------------------------------


def test_fetch_result_insert_and_retrieve(db: Path) -> None:
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/foo")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="# Foo\n\nContent here.",
        scrape_status="full",
        newsletter_id=nl_id,
        content_date=date(2026, 2, 28),
        title="Foo Article",
        author="Alice",
        url="https://medium.com/article/foo",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert len(rows) == 1
    assert rows[0].url == "https://medium.com/article/foo"
    assert rows[0].title == "Foo Article"
    assert rows[0].author == "Alice"
    assert "Content here" in rows[0].content_md


def test_fetch_result_status_advances(db: Path) -> None:
    """Status should advance from partial to full."""
    _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/advance")

    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="Short version",
        scrape_status="partial",
        db_path=db,
    )
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="Much longer full version of the article content",
        scrape_status="full",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.content_md == "Much longer full version of the article content"
    assert row.scrape_status == "full"


def test_fetch_result_status_does_not_regress(db: Path) -> None:
    """Status should never go backwards (e.g. full → snippet_only)."""
    _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/noregress")

    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="Full article body",
        scrape_status="full",
        db_path=db,
    )
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="",
        scrape_status="snippet_only",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.scrape_status == "full"
    assert row.content_md == "Full article body"


def test_fetch_result_preserves_existing_title(db: Path) -> None:
    """fetch_and_cache with empty title should not blank existing title."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/title")

    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Good Title From SubscriptionItemRef",
        db_path=db,
    )
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="Full content",
        scrape_status="full",
        title="",  # fetch_and_cache default
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Good Title From SubscriptionItemRef"
    assert row.content_md == "Full content"


def test_fetch_result_sets_attempts_not_accumulates(db: Path) -> None:
    """fetch_attempts should be set to the provided value, not added."""
    cid = make_content_id("medium", "https://medium.com/article/attempts")

    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="",
        scrape_status="snippet_only",
        fetch_attempts=2,
        db_path=db,
    )
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="Full content",
        scrape_status="full",
        fetch_attempts=1,
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.fetch_attempts == 1  # set, not 2+1=3


def test_fetch_result_snippet_only_not_downgraded_by_stub(db: Path) -> None:
    """snippet_only should not be downgraded by a subsequent stub upsert."""
    nl_id = _make_newsletter(db)
    cid = make_content_id("medium", "https://medium.com/article/snippet")

    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="snippet text",
        scrape_status="snippet_only",
        db_path=db,
    )
    upsert_content_stub(
        content_id=cid,
        newsletter_id=nl_id,
        source_key="medium",
        title="Title",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.scrape_status == "snippet_only"
    assert row.content_md == "snippet text"


# ---------------------------------------------------------------------------
# vector_status
# ---------------------------------------------------------------------------


def test_set_vector_status(db: Path) -> None:
    cid = make_content_id("medium", "https://medium.com/a")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="content",
        scrape_status="full",
        title="A",
        db_path=db,
    )
    set_vector_status(cid, "indexed", db_path=db)
    rows = get_contents(db_path=db)
    assert rows[0].vector_status == "indexed"


def test_fetch_result_preserves_vector_status(db: Path) -> None:
    cid = make_content_id("medium", "https://medium.com/a")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="v1",
        scrape_status="partial",
        title="A",
        db_path=db,
    )
    set_vector_status(cid, "indexed", db_path=db)
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="v2 longer content",
        scrape_status="full",
        title="A",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert rows[0].vector_status == "indexed"


# ---------------------------------------------------------------------------
# get_contents filters
# ---------------------------------------------------------------------------


def test_get_contents_since_filter(db: Path) -> None:
    """since filter ignores content_date when engagement/ingestion is recent."""
    upsert_content_result(
        content_id=make_content_id("medium", "https://medium.com/old"),
        source_key="medium",
        content_date=date(2025, 12, 1),
        title="Old",
        content_md="old",
        scrape_status="full",
        url="https://medium.com/old",
        db_path=db,
    )
    upsert_content_result(
        content_id=make_content_id("medium", "https://medium.com/new"),
        source_key="medium",
        content_date=date(2026, 2, 28),
        title="New",
        content_md="new",
        scrape_status="full",
        url="https://medium.com/new",
        db_path=db,
    )

    # Both rows were stored "now", so since=today returns both
    rows = get_contents(since=datetime.now(tz=timezone.utc).date(), db_path=db)
    assert len(rows) == 2

    # A future date filters out everything
    rows = get_contents(since=date(2099, 1, 1), db_path=db)
    assert len(rows) == 0


def test_get_contents_no_filter(db: Path) -> None:
    upsert_content_result(
        content_id=make_content_id("medium", "https://medium.com/a"),
        source_key="medium",
        content_date=date(2026, 1, 1),
        title="A",
        content_md="a",
        scrape_status="full",
        db_path=db,
    )
    upsert_content_result(
        content_id=make_content_id("medium", "https://medium.com/b"),
        source_key="medium",
        content_date=date(2026, 2, 1),
        title="B",
        content_md="b",
        scrape_status="full",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert len(rows) == 2


def test_none_content_date(db: Path) -> None:
    upsert_content_result(
        content_id=make_content_id("medium", "https://medium.com/nodatearticle"),
        source_key="medium",
        content_date=None,
        title="No Date",
        content_md="content",
        scrape_status="full",
        db_path=db,
    )
    rows = get_contents(db_path=db)
    assert rows[0].content_date is None


def test_get_contents_by_vector_status(db: Path) -> None:
    cid_a = make_content_id("medium", "https://medium.com/a")
    cid_b = make_content_id("medium", "https://medium.com/b")
    upsert_content_result(
        content_id=cid_a,
        source_key="medium",
        title="A",
        content_md="content",
        scrape_status="full",
        url="https://medium.com/a",
        db_path=db,
    )
    upsert_content_result(
        content_id=cid_b,
        source_key="medium",
        title="B",
        content_md="content",
        scrape_status="full",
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


# ---------------------------------------------------------------------------
# delete_content / update_content_metadata
# ---------------------------------------------------------------------------


def test_delete_content(db: Path) -> None:
    cid = make_content_id("medium", "https://medium.com/to-delete")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        title="Delete Me",
        content_md="content",
        scrape_status="full",
        db_path=db,
    )
    assert get_content_by_id(cid, db_path=db) is not None
    delete_content(cid, db_path=db)
    assert get_content_by_id(cid, db_path=db) is None


def test_delete_content_nonexistent(db: Path) -> None:
    """Deleting a non-existent content_id is a no-op (no error)."""
    delete_content("does-not-exist", db_path=db)


def test_update_content_metadata(db: Path) -> None:
    cid = make_content_id("medium", "https://medium.com/editable")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        title="Old Title",
        author="Old Author",
        content_date=date(2026, 1, 1),
        content_md="content",
        scrape_status="full",
        db_path=db,
    )
    update_content_metadata(
        cid,
        title="New Title",
        author="New Author",
        content_date=date(2026, 6, 15),
        db_path=db,
    )
    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "New Title"
    assert row.author == "New Author"
    assert row.content_date == date(2026, 6, 15)


def test_update_content_metadata_partial(db: Path) -> None:
    """Updating only title should leave author unchanged."""
    cid = make_content_id("medium", "https://medium.com/partial")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        title="Original",
        author="Keep Me",
        content_md="content",
        scrape_status="full",
        db_path=db,
    )
    update_content_metadata(cid, title="Updated", db_path=db)
    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Updated"
    assert row.author == "Keep Me"


def test_update_content_metadata_noop(db: Path) -> None:
    """Calling with all None kwargs is a no-op."""
    cid = make_content_id("medium", "https://medium.com/noop")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        title="Unchanged",
        content_md="content",
        scrape_status="full",
        db_path=db,
    )
    update_content_metadata(cid, db_path=db)
    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Unchanged"


# ── Topic Card (topic_attrs) ────────────────────────────────────────────────


def test_get_topic_card_empty(db: Path) -> None:
    from knowledge.store import get_topic_card

    assert get_topic_card("missing-id", db_path=db) == {}


def test_get_topic_card_excludes_closed_rows(db: Path) -> None:
    from knowledge.store import apply_topic_diff, get_topic_card

    apply_topic_diff(
        "c1",
        {"title": "Old"},
        generator_version="v4.0",
        db_path=db,
    )
    apply_topic_diff(
        "c1",
        {},  # drops title → closes it
        generator_version="v4.0",
        db_path=db,
    )
    assert get_topic_card("c1", db_path=db) == {}


def test_get_topic_card_decodes_list_attributes(db: Path) -> None:
    """`candidate_tie_backs` stored as JSON string, returned as Python list."""
    from knowledge.store import apply_topic_diff, get_topic_card

    apply_topic_diff(
        "c1",
        {
            "title": "Some article",
            "candidate_tie_backs": ["dbt models", "Airflow DAG retries"],
        },
        generator_version="v4.0",
        db_path=db,
    )
    card = get_topic_card("c1", db_path=db)
    assert card["title"] == "Some article"
    assert card["candidate_tie_backs"] == ["dbt models", "Airflow DAG retries"]


def test_apply_topic_diff_first_time(db: Path) -> None:
    from knowledge.store import apply_topic_diff, get_topic_card

    apply_topic_diff(
        "c1",
        {"title": "X", "core_mechanism": "Y"},
        generator_version="v4.0",
        db_path=db,
    )
    assert get_topic_card("c1", db_path=db) == {"title": "X", "core_mechanism": "Y"}


def test_apply_topic_diff_idempotent(db: Path) -> None:
    """Same content + same attrs → zero new rows, zero closures."""
    import sqlite3

    from knowledge.store import apply_topic_diff

    apply_topic_diff(
        "c1",
        {"title": "X"},
        generator_version="v4.0",
        db_path=db,
    )
    conn = sqlite3.connect(db)
    try:
        before = conn.execute("SELECT COUNT(*) FROM topic_attrs").fetchone()[0]
    finally:
        conn.close()

    apply_topic_diff(
        "c1",
        {"title": "X"},
        generator_version="v4.0",
        db_path=db,
    )
    conn = sqlite3.connect(db)
    try:
        after = conn.execute("SELECT COUNT(*) FROM topic_attrs").fetchone()[0]
    finally:
        conn.close()
    assert before == after


def test_apply_topic_diff_re_extraction_with_new_prompt(db: Path) -> None:
    """New generator_version + changed values → old rows closed,
    new inserted; unchanged attrs no-op."""
    import sqlite3

    from knowledge.store import apply_topic_diff, get_topic_card

    apply_topic_diff(
        "c1",
        {"title": "X", "core_mechanism": "Y"},
        generator_version="v4.0",
        db_path=db,
    )
    apply_topic_diff(
        "c1",
        {"title": "X", "core_mechanism": "Z"},  # core_mechanism changed
        generator_version="v4.1",
        db_path=db,
    )
    assert get_topic_card("c1", db_path=db) == {"title": "X", "core_mechanism": "Z"}

    conn = sqlite3.connect(db)
    try:
        title_rows = conn.execute(
            "SELECT COUNT(*) FROM topic_attrs "
            "WHERE content_id = 'c1' AND attribute = 'title'"
        ).fetchone()[0]
        mech_rows = conn.execute(
            "SELECT value, valid_to FROM topic_attrs "
            "WHERE content_id = 'c1' AND attribute = 'core_mechanism' ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    # title unchanged → exactly 1 row (no churn)
    assert title_rows == 1
    # core_mechanism changed → 2 rows (closed + current)
    assert len(mech_rows) == 2
    assert mech_rows[0][0] == "Y" and mech_rows[0][1] is not None
    assert mech_rows[1][0] == "Z" and mech_rows[1][1] is None


def test_apply_topic_diff_propagates_title_to_contents(db: Path) -> None:
    """Extraction-is-canonical: Topic Card title overwrites contents.title,
    even when contents already has a non-empty title (e.g. the Facebook
    fetcher's bogus poster-name placeholder)."""
    from knowledge.store import apply_topic_diff, get_topic_card

    cid = make_content_id("facebook", "https://facebook.com/post/pfbid123")
    upsert_content_result(
        content_id=cid,
        source_key="facebook",
        content_md="some body",
        scrape_status="full",
        title="Data Science Dojo",  # bogus poster-name title from FB fetcher
        author="Data Science Dojo",
        db_path=db,
    )

    apply_topic_diff(
        cid,
        {"title": "Spotify's Three-Stage LLM Eval Funnel for AI Experiments"},
        generator_version="v4",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    card = get_topic_card(cid, db_path=db)
    assert row is not None
    assert row.title == card["title"], (
        f"contents.title ({row.title!r}) != topic_attrs.title "
        f"({card['title']!r}) after apply_topic_diff — propagation regression"
    )
    assert row.title == "Spotify's Three-Stage LLM Eval Funnel for AI Experiments"


def test_apply_topic_diff_without_title_leaves_contents_title_unchanged(
    db: Path,
) -> None:
    """A Topic Card that omits `title` must not clobber contents.title with
    an empty string — omission ≠ overwrite."""
    from knowledge.store import apply_topic_diff

    cid = make_content_id("medium", "https://medium.com/article/foo")
    upsert_content_result(
        content_id=cid,
        source_key="medium",
        content_md="some body",
        scrape_status="full",
        title="Original Medium Title",
        author="Alice",
        db_path=db,
    )

    apply_topic_diff(
        cid,
        {"core_mechanism": "Y"},  # no `title` key
        generator_version="v4",
        db_path=db,
    )

    row = get_content_by_id(cid, db_path=db)
    assert row is not None
    assert row.title == "Original Medium Title"


# ── get_topic_card_generator_version ────────────────────────────────────────


def test_get_topic_card_generator_version_returns_current_version(db: Path) -> None:
    """When a Topic Card exists, return its current `generator_version`."""
    from knowledge.store import apply_topic_diff, get_topic_card_generator_version

    apply_topic_diff(
        "c1",
        {"title": "T", "core_mechanism": "M"},
        generator_version="v5",
        db_path=db,
    )
    assert get_topic_card_generator_version("c1", db_path=db) == "v5"


def test_get_topic_card_generator_version_returns_none_when_missing(db: Path) -> None:
    """No card → None (not an error)."""
    from knowledge.store import get_topic_card_generator_version

    assert get_topic_card_generator_version("never-extracted", db_path=db) is None


def test_get_topic_card_generator_version_reflects_re_extraction(db: Path) -> None:
    """Re-extracting under a new label updates the returned version."""
    from knowledge.store import apply_topic_diff, get_topic_card_generator_version

    apply_topic_diff("c1", {"title": "T"}, generator_version="v4", db_path=db)
    assert get_topic_card_generator_version("c1", db_path=db) == "v4"

    apply_topic_diff("c1", {"title": "T'"}, generator_version="v5", db_path=db)
    assert get_topic_card_generator_version("c1", db_path=db) == "v5"


# ---------------------------------------------------------------------------
# get_content_by_url — source-preference ordering
# ---------------------------------------------------------------------------


def test_get_content_by_url_prefers_subscription_over_user(db: Path) -> None:
    """When the same URL has both a subscription row and a content_origin='user'
    row, return the subscription row — the subscription handler chain owns
    the right tier routing (e.g. kp_queue_cache for kp_queue items)."""
    from knowledge.store import get_content_by_url

    url = "https://www.youtube.com/watch?v=abc123"

    upsert_content_stub(
        content_id="user::" + url,
        source_key="youtube",
        title="User-fetched",
        url=url,
        content_origin="user",
        db_path=db,
    )
    upsert_content_stub(
        content_id="kp_queue::" + url,
        source_key="kp_queue",
        title="Queue item",
        url=url,
        content_origin="kp_queue",
        db_path=db,
    )

    row = get_content_by_url(url, db_path=db)
    assert row is not None
    assert row.source_key == "kp_queue"
    assert row.content_origin == "kp_queue"


def test_newsletter_stored_at_uses_iso_utc_offset_form(tmp_path):
    """All persisted timestamps carry +00:00 (now_iso shape), not the legacy Z form."""
    db = tmp_path / "corpus.db"
    nid = upsert_newsletter("medium", date(2026, 7, 10), "T", "b", db_path=db)
    with sqlite3.connect(db) as conn:
        raw = conn.execute(
            "SELECT stored_at FROM newsletters WHERE id = ?", (nid,)
        ).fetchone()[0]
    assert raw.endswith("+00:00"), raw


def test_touch_content_last_accessed_uses_iso_utc_offset_form(tmp_path):
    """touch_content stamps last_accessed_at in the +00:00 now_iso shape."""
    db = tmp_path / "corpus.db"
    upsert_content_stub("s::1", "medium", "T", db_path=db)
    touch_content("s::1", db_path=db)
    with sqlite3.connect(db) as conn:
        raw = conn.execute(
            "SELECT last_accessed_at FROM contents WHERE content_id = 's::1'"
        ).fetchone()[0]
    assert raw.endswith("+00:00"), raw


def test_ddl_default_timestamps_use_iso_utc_offset_form(tmp_path):
    """A raw INSERT that omits stored_at gets a +00:00 default from the DDL."""
    db = tmp_path / "corpus.db"
    upsert_content_stub("s::1", "medium", "T", db_path=db)  # forces DDL init
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO newsletters (source_key, newsletter_date) VALUES ('m', '2026-07-10')"
        )
        raw = conn.execute(
            "SELECT stored_at FROM newsletters WHERE source_key='m'"
        ).fetchone()[0]
    assert raw.endswith("+00:00"), raw


def test_first_connect_rewrites_legacy_z_rows_and_stamps_user_version(tmp_path):
    """Opening a pre-Phase-1 corpus DB (Z-form rows, user_version 0) rewrites
    timestamps to +00:00 and stamps user_version=1."""
    db = tmp_path / "corpus.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(
            """
            CREATE TABLE newsletters (
                id INTEGER PRIMARY KEY AUTOINCREMENT, gmail_message_id TEXT,
                source_key TEXT NOT NULL, newsletter_date DATE,
                subject TEXT NOT NULL DEFAULT '', content_md TEXT NOT NULL DEFAULT '',
                stored_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
                UNIQUE(source_key, newsletter_date)
            );
            INSERT INTO newsletters (source_key, newsletter_date, stored_at)
            VALUES ('m', '2026-07-01', '2026-07-01T10:00:00Z');
            """
        )
    upsert_content_stub("s::1", "medium", "T", db_path=db)  # first store connect
    with sqlite3.connect(db) as conn:
        raw = conn.execute(
            "SELECT stored_at FROM newsletters WHERE source_key='m'"
        ).fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert raw == "2026-07-01T10:00:00+00:00", raw
    assert version == 1
