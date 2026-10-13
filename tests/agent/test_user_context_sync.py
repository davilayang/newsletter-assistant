"""Session-start sync of the user's Notion "Agent Context" pages into the
versioned `context_pages` store.

The Notion SDK client is the only fake (`FakeNotion`, built from the scrubbed
real responses); the store is the real one on a temp `user_model.db`.
"""

import logging
import sqlite3

from pathlib import Path
from unittest.mock import patch

import pytest

from .test_user_context_e2e import FakeNotion

OLD = "2026-10-01T09:00:00.000Z"
NEW = "2026-10-02T09:00:00.000Z"


@pytest.fixture
def env(tmp_path, monkeypatch):
    from core.config import Settings, settings
    from knowledge import user_store

    # Fail on a missing field before touching `settings`: a failed setattr on
    # a pydantic Settings prints its repr, which carries live API keys.
    for field in ("notion_lookup_token", "notion_context_data_source_id"):
        assert field in Settings.model_fields
    db = tmp_path / "user_model.db"
    monkeypatch.setattr(user_store, "DB_PATH", db)
    monkeypatch.setattr(settings, "notion_lookup_token", "secret_test")
    monkeypatch.setattr(settings, "notion_context_data_source_id", "ctx-ds")
    fake = FakeNotion()
    fake.add(
        "page-kos", name="Knowledge OS", aliases="kos", body="Five lanes.", edited=OLD
    )
    fake.add(
        "page-pricing", name="Pricing pipeline", aliases="", body="Airflow.", edited=OLD
    )
    from agent.tools import user_context

    monkeypatch.setattr(user_context, "_notion_client", None, raising=False)
    with patch.object(user_context, "NotionClient", return_value=fake) as built:
        yield db, fake, built


def _rows(db: Path, page_id: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM context_pages WHERE notion_page_id = ? ORDER BY id",
            (page_id,),
        ).fetchall()
    finally:
        conn.close()


def _table(db: Path) -> list[dict]:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return [
            dict(r) for r in conn.execute("SELECT * FROM context_pages ORDER BY id")
        ]
    finally:
        conn.close()


def _current(db: Path) -> dict[str, str]:
    from knowledge.user_store import list_current_context_pages

    return {p.notion_page_id: p.body_md for p in list_current_context_pages(db_path=db)}


def _sync() -> None:
    from agent.tools import user_context

    user_context.sync_user_context()


def test_first_sync_writes_every_active_page(env) -> None:
    db, _, _ = env
    _sync()
    assert _current(db) == {"page-kos": "Five lanes.", "page-pricing": "Airflow."}


def test_client_has_a_short_timeout_and_no_retry(env) -> None:
    _, _, built = env
    _sync()
    _sync()
    assert built.call_count == 1  # one client, reused across syncs
    assert built.call_args.kwargs["timeout_ms"] == 3000
    assert built.call_args.kwargs["retry"] is False
    assert built.call_args.kwargs["auth"] == "secret_test"


def test_the_query_names_the_context_data_source(env) -> None:
    _, fake, _ = env
    _sync()
    assert fake.query_calls[0]["data_source_id"] == "ctx-ds"


def test_an_unedited_page_is_not_fetched_again(env) -> None:
    _, fake, _ = env
    _sync()
    fake.markdown_calls.clear()
    _sync()
    assert fake.markdown_calls == []


def test_an_edited_page_is_fetched_and_versioned(env) -> None:
    db, fake, _ = env
    _sync()
    fake.bodies["page-kos"] = "Six lanes."
    fake.row("page-kos")["last_edited_time"] = NEW
    fake.markdown_calls.clear()

    _sync()

    assert fake.markdown_calls == ["page-kos"]
    assert _current(db)["page-kos"] == "Six lanes."
    assert len(_rows(db, "page-kos")) == 2


def test_an_edit_in_the_same_minute_as_the_last_fetch_is_caught(env) -> None:
    """Notion reports last_edited_time to the minute. A fetch at 10:15:40 of a
    page edited at 10:15:20 stores "10:15"; a second edit at 10:15:50 still
    reads "10:15". So a page whose edit minute is the minute it was last
    fetched is fetched again, and once a fetch lands in a later minute it is
    not."""
    db, fake, _ = env
    fake.row("page-kos")["last_edited_time"] = "2026-10-11T10:15:00.000Z"
    _sync()
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE context_pages SET synced_at = '2026-10-11T10:15:40+00:00'"
            " WHERE notion_page_id = 'page-kos' AND valid_to IS NULL"
        )
    fake.bodies["page-kos"] = "Edited again in the same minute."
    fake.markdown_calls.clear()

    _sync()

    assert fake.markdown_calls == ["page-kos"]
    assert _current(db)["page-kos"] == "Edited again in the same minute."

    # That fetch ran in a later minute, so the window has closed.
    fake.markdown_calls.clear()
    _sync()
    assert fake.markdown_calls == []


def test_unchecked_and_removed_pages_are_closed(env) -> None:
    db, fake, _ = env
    _sync()
    fake.row("page-pricing")["properties"]["Is Active"]["checkbox"] = False
    _sync()
    assert set(_current(db)) == {"page-kos"}

    fake.rows = [r for r in fake.rows if r["id"] != "page-kos"]
    _sync()
    assert _current(db) == {}
    assert len(_rows(db, "page-kos")) == 1  # history kept


def test_every_row_is_read_when_notion_pages_its_results(env) -> None:
    db, fake, _ = env
    fake.add("page-third", name="Third", aliases="", body="Third body.", edited=OLD)
    fake.page_size = 2

    _sync()

    assert set(_current(db)) == {"page-kos", "page-pricing", "page-third"}
    assert len(fake.query_calls) == 2


def test_a_listing_that_fails_part_way_leaves_the_db_untouched(env, caplog) -> None:
    db, fake, _ = env
    fake.add("page-third", name="Third", aliases="", body="Third body.", edited=OLD)
    fake.page_size = 2
    _sync()
    before = _table(db)
    fake.bodies["page-kos"] = "Six lanes."
    fake.row("page-kos")["last_edited_time"] = NEW
    fake.fail_from_page = 1  # the first page answers, the second raises

    with caplog.at_level(logging.WARNING):
        _sync()

    assert _table(db) == before
    assert "user_context sync failed" in caplog.text


def test_notions_truncated_flag_is_stored(env) -> None:
    from knowledge.user_store import list_current_context_pages

    db, fake, _ = env
    fake.truncated.add("page-kos")
    _sync()
    flags = {
        p.notion_page_id: p.truncated for p in list_current_context_pages(db_path=db)
    }
    assert flags == {"page-kos": True, "page-pricing": False}


def test_a_failed_page_fetch_neither_writes_nor_closes_that_page(env) -> None:
    db, fake, _ = env
    _sync()
    fake.bodies["page-kos"] = "Six lanes."
    fake.row("page-kos")["last_edited_time"] = NEW
    fake.bodies["page-pricing"] = "Dagster now."
    fake.row("page-pricing")["last_edited_time"] = NEW
    fake.fail_markdown = {"page-kos"}

    _sync()

    assert _current(db) == {"page-kos": "Five lanes.", "page-pricing": "Dagster now."}
    assert len(_rows(db, "page-kos")) == 1


def test_a_notion_outage_leaves_the_db_untouched_and_does_not_raise(
    env, caplog
) -> None:
    db, fake, _ = env
    _sync()
    before = _table(db)
    fake.bodies["page-kos"] = "Six lanes."
    fake.row("page-kos")["last_edited_time"] = NEW
    fake.fail = True

    with caplog.at_level(logging.WARNING):
        _sync()

    assert _table(db) == before
    assert "user_context sync failed" in caplog.text


@pytest.mark.parametrize(
    "token,ctx", [("", "ctx-ds"), ("secret_test", "")], ids=["no-token", "no-id"]
)
def test_not_configured_builds_no_client(env, monkeypatch, token, ctx) -> None:
    from core.config import settings

    db, _, built = env
    monkeypatch.setattr(settings, "notion_lookup_token", token)
    monkeypatch.setattr(settings, "notion_context_data_source_id", ctx)

    _sync()

    built.assert_not_called()
    assert _current(db) == {}


def test_file_links_are_stored_as_placeholders(env) -> None:
    """Text-first: Notion re-signs a file link on every fetch, so a stored link
    would make every fetch of an unedited page look like an edit."""
    db, fake, _ = env
    signed = fake.markdown_template["markdown"]
    fake.bodies["page-kos"] = signed
    _sync()
    body = _current(db)["page-kos"]
    assert "prod-files-secure" not in body
    assert "[image]" in body
    assert "Sample body line one." in body

    fake.bodies["page-kos"] = signed.replace("X-Amz-Signature=0", "X-Amz-Signature=1")
    fake.row("page-kos")["last_edited_time"] = NEW
    _sync()
    assert len(_rows(db, "page-kos")) == 1


def test_an_image_caption_is_kept_in_the_placeholder(env) -> None:
    db, fake, _ = env
    fake.bodies["page-kos"] = fake.markdown_template["markdown"].replace(
        "![](", "![Recall lanes diagram]("
    )
    _sync()
    assert "[image: Recall lanes diagram]" in _current(db)["page-kos"]


def test_a_file_link_becomes_a_file_placeholder(env) -> None:
    db, fake, _ = env
    link = fake.markdown_template["markdown"].split("](")[1].split(")")[0]
    fake.bodies["page-kos"] = f"Spec attached: [design.pdf]({link})"
    _sync()
    body = _current(db)["page-kos"]
    assert body == "Spec attached: [file: design.pdf]"


def test_the_sync_logs_what_it_did(env, caplog) -> None:
    _, fake, _ = env
    with caplog.at_level(logging.INFO):
        _sync()
    assert "user_context sync: 2 seen" in caplog.text
    assert "2 created" in caplog.text


def test_a_page_made_current_by_another_sync_mid_run_is_not_closed(env) -> None:
    from knowledge import user_store

    db, fake, _ = env
    real_query = fake.data_sources.query.side_effect

    def query_then_rival_writes(**kwargs):
        out = real_query(**kwargs)
        user_store.upsert_context_page(
            "page-rival",
            name="Rival",
            aliases="",
            body_md="Written by an overlapping sync.",
            truncated=False,
            notion_edited_at=NEW,
            db_path=db,
        )
        return out

    fake.data_sources.query.side_effect = query_then_rival_writes
    _sync()
    assert "page-rival" in _current(db)


SIGNED = (
    "https://prod-files-secure.s3.us-west-2.amazonaws.com/abc/def/design.pdf"
    "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=0"
)


def _stored(env, markdown: str) -> str:
    db, fake, _ = env
    fake.bodies["page-kos"] = markdown
    _sync()
    return _current(db)["page-kos"]


def test_an_external_image_becomes_a_placeholder(env) -> None:
    body = _stored(env, "See ![the chart](https://example.com/chart.png) here.")
    assert body == "See [image: the chart] here."


def test_a_notion_file_tag_becomes_a_file_placeholder(env) -> None:
    body = _stored(env, f'Spec: <file src="{SIGNED}">design.pdf</file> done')
    assert body == "Spec: [file: design.pdf] done"
    assert "prod-files-secure" not in body and "X-Amz" not in body


def test_self_closing_and_image_tags_become_placeholders(env) -> None:
    body = _stored(
        env, f'<pdf src="{SIGNED}"/> and <image src="{SIGNED}">pic</image> end'
    )
    assert body == "[file] and [image: pic] end"


def test_a_signed_url_with_parentheses_leaves_no_residue(env) -> None:
    url = SIGNED.replace("design.pdf", "image(1).png")
    body = _stored(env, f"A ![]({url}) B [note]({url}) C")
    assert body == "A [image] B [file: note] C"


def test_escaped_brackets_in_a_caption_are_handled(env) -> None:
    body = _stored(env, f"![a\\]b]({SIGNED}) tail")
    assert body == "[image: a\\]b] tail"


def test_the_sync_log_counts_pages_it_did_not_fetch(env, caplog) -> None:
    _sync()
    caplog.clear()
    with caplog.at_level(logging.INFO):
        _sync()
    assert "2 not fetched" in caplog.text


def test_a_page_made_current_just_before_the_closing_step_is_not_closed(env) -> None:
    from knowledge import user_store

    db, _, _ = env
    real_close = user_store.close_context_pages_except

    def rival_then_close(*args, **kwargs):
        user_store.upsert_context_page(
            "page-late-rival",
            name="Late rival",
            aliases="",
            body_md="Written by an overlapping sync.",
            truncated=False,
            notion_edited_at=NEW,
            db_path=db,
        )
        return real_close(*args, **kwargs)

    with patch.object(user_store, "close_context_pages_except", rival_then_close):
        _sync()
    assert "page-late-rival" in _current(db)


S3 = "https://prod-files-secure.s3.us-west-2.amazonaws.com/abc"
SIG = "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=0"


def _no_signed_link(body: str) -> None:
    assert "prod-files-secure" not in body and "X-Amz" not in body


def test_an_image_url_with_nested_parentheses_leaves_no_signed_link(env) -> None:
    _no_signed_link(_stored(env, f"![chart]({S3}/a(b(c)).png{SIG}) end"))


def test_an_image_with_a_title_leaves_no_signed_link(env) -> None:
    _no_signed_link(_stored(env, f'![cap]({S3}/a.png{SIG} "title") end'))


def test_a_data_src_tag_leaves_no_signed_link(env) -> None:
    _no_signed_link(_stored(env, f'<div data-src="{S3}/a.png{SIG}">x</div> end'))
