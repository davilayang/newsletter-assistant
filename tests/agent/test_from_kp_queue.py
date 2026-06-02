# tests/agent/test_from_kp_queue.py
"""Unit tests for the kp_queue subscription source.

Covers:
- fetch_kp_queue_subscription: Notion query happy path, topic filter,
  empty result, missing-env config error, Notion API failure.
- try_load_cached_extraction: hit (composes Topic Card markdown), miss,
  sqlite OperationalError.
- lookup_notion_page_id_for_url: hit / miss.
- mark_consumed: writes the right Notion property; swallows API errors.
- tools/subscriptions.py kp_queue dispatch in both fetch_subscription
  (listing path) and fetch_subscription_item (cache tier + Consumed
  write-back).
"""

import json
import sqlite3

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


_NOTION_TOKEN = "secret_test"
_DB_ID = "db-id"
_DS_ID = "ds-id"


@pytest.fixture
def kp_env(monkeypatch):
    """Populate the three Notion env vars on core.settings for the duration
    of one test."""
    from core.config import settings

    monkeypatch.setattr(settings, "notion_integration_token", _NOTION_TOKEN)
    monkeypatch.setattr(settings, "notion_queue_db_id", _DB_ID)
    monkeypatch.setattr(settings, "notion_queue_data_source_id", _DS_ID)
    yield


@pytest.fixture
def queue_db(tmp_path: Path) -> Path:
    """Build a minimal kp queue.db fixture with two rows: one extracted,
    one not."""
    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id              TEXT PRIMARY KEY,
            url                         TEXT NOT NULL,
            canonical_url               TEXT,
            content_type                TEXT,
            raw_content                 TEXT,
            fetched_at                  TEXT,
            fetch_tier                  TEXT,
            fetch_tier_log              TEXT,
            fetched_content_char_count  INTEGER,
            content_hash                TEXT,
            extracted_at                TEXT,
            extraction_prompt_label     TEXT,
            extraction_model            TEXT,
            prompt_sha256               TEXT,
            tokens_in                   INTEGER,
            tokens_out                  INTEGER,
            extraction_payload          TEXT,
            error_text                  TEXT
        );
        """
    )
    payload = {
        "extracted_title": "Best paper ever",
        "core_mechanism": "Henry trains models to do X.",
        "best_example": "Microsoft used this in production.",
        "transferable_pattern": "Doing X lets you achieve Y.",
        "main_tension": "Speed vs accuracy.",
        "candidate_tie_backs": ["RLHF", "Direct preference optimisation"],
    }
    conn.execute(
        """
        INSERT INTO queue_items (
            notion_page_id, url, canonical_url, content_type,
            extracted_at, extraction_payload
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            "page-A",
            "https://arxiv.org/abs/2605.00001",
            "https://arxiv.org/abs/2605.00001",
            "arXiv",
            "2026-05-30T12:00:00Z",
            json.dumps(payload),
        ),
    )
    conn.execute(
        """
        INSERT INTO queue_items (
            notion_page_id, url, canonical_url, content_type
        ) VALUES (?, ?, ?, ?)
        """,
        (
            "page-B",
            "https://example.com/not-extracted",
            "https://example.com/not-extracted",
            "Article",
        ),
    )
    conn.commit()
    conn.close()
    return db_path


def _make_notion_page(
    *,
    page_id: str,
    name: str,
    url: str,
    author: str = "",
    content_type: str = "Article",
) -> dict:
    return {
        "id": page_id,
        "properties": {
            "Name": {"title": [{"plain_text": name}]},
            "URL": {"url": url},
            "Author": {"rich_text": [{"plain_text": author}] if author else []},
            "Content Type": {"select": {"name": content_type}},
        },
    }


# ---------------------------------------------------------------------------
# fetch_kp_queue_subscription
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_returns_listing(kp_env, queue_db):
    """Happy path: Notion query returns rows → numbered listing string +
    one upsert_content_stub call per item."""
    pages = [
        _make_notion_page(
            page_id="p1",
            name="Article One",
            url="https://example.com/one",
            content_type="Article",
        ),
        _make_notion_page(
            page_id="p2",
            name="Paper Two",
            url="https://arxiv.org/abs/2605.00002",
            content_type="arXiv",
        ),
    ]

    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": pages}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ),
        patch(
            "agent.subscriptions.from_kp_queue.store.upsert_content_stub"
        ) as mock_upsert,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription(
            "kp_queue", str(queue_db), max_results=10
        )

    assert "Article One" in result
    assert "Paper Two" in result
    assert "[arXiv]" in result
    assert mock_upsert.call_count == 2
    # First upsert: content_origin tagged "kp_queue", source_key="kp_queue"
    kwargs = mock_upsert.call_args_list[0].kwargs
    assert kwargs["content_origin"] == "kp_queue"
    assert kwargs["source_key"] == "kp_queue"
    assert kwargs["title"] == "Article One"


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_topic_filter(kp_env, queue_db):
    """Topic filter is case-insensitive substring on the title."""
    pages = [
        _make_notion_page(page_id="p1", name="Apple paper", url="https://x/1"),
        _make_notion_page(page_id="p2", name="Banana paper", url="https://x/2"),
    ]
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": pages}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ),
        patch("agent.subscriptions.from_kp_queue.store.upsert_content_stub"),
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription(
            "kp_queue", str(queue_db), topic="apple"
        )

    assert "Apple paper" in result
    assert "Banana paper" not in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_empty(kp_env, queue_db):
    """Empty Notion response → user-facing 'no items' string."""
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": []}

    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue", str(queue_db))

    assert "No kp_queue items found" in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_missing_env(monkeypatch, queue_db):
    """Missing Notion env vars → config-error string, no Notion call."""
    from core.config import settings

    monkeypatch.setattr(settings, "notion_integration_token", "")
    monkeypatch.setattr(settings, "notion_queue_db_id", "")
    monkeypatch.setattr(settings, "notion_queue_data_source_id", "")

    from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

    result = await fetch_kp_queue_subscription("kp_queue", str(queue_db))
    assert "not configured" in result
    assert "NOTION_INTEGRATION_TOKEN" in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_api_error(kp_env, queue_db):
    """Notion HTTP error → user-facing failure string (matches RSS/YouTube
    error shape)."""
    fake_client = MagicMock()
    fake_client.data_sources.query.side_effect = httpx.ConnectError("boom")

    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue", str(queue_db))

    assert "Couldn't reach" in result
    assert "kp_queue" in result


# ---------------------------------------------------------------------------
# try_load_cached_extraction
# ---------------------------------------------------------------------------


def test_try_load_cached_extraction_hit(queue_db):
    from agent.subscriptions.from_kp_queue import try_load_cached_extraction

    md = try_load_cached_extraction("https://arxiv.org/abs/2605.00001", str(queue_db))
    assert md is not None
    assert "Best paper ever" in md
    assert "## Core mechanism" in md
    assert "Henry trains models" in md
    assert "## Best example" in md
    assert "Microsoft used this" in md
    assert "## Candidate tie-backs" in md
    assert "- RLHF" in md


def test_try_load_cached_extraction_miss_unknown_url(queue_db):
    from agent.subscriptions.from_kp_queue import try_load_cached_extraction

    md = try_load_cached_extraction("https://nowhere.example/", str(queue_db))
    assert md is None


def test_try_load_cached_extraction_miss_not_yet_extracted(queue_db):
    """page-B has no extracted_at → cache miss, caller falls through to fetch."""
    from agent.subscriptions.from_kp_queue import try_load_cached_extraction

    md = try_load_cached_extraction("https://example.com/not-extracted", str(queue_db))
    assert md is None


def test_try_load_cached_extraction_db_missing(tmp_path):
    """Missing kp queue.db file → None, no exception."""
    from agent.subscriptions.from_kp_queue import try_load_cached_extraction

    md = try_load_cached_extraction(
        "https://example.com/x", str(tmp_path / "no-such.db")
    )
    assert md is None


# ---------------------------------------------------------------------------
# lookup_notion_page_id_for_url
# ---------------------------------------------------------------------------


def test_lookup_notion_page_id_for_url_hit(queue_db):
    from agent.subscriptions.from_kp_queue import lookup_notion_page_id_for_url

    page_id = lookup_notion_page_id_for_url(
        "https://example.com/not-extracted", str(queue_db)
    )
    assert page_id == "page-B"


def test_lookup_notion_page_id_for_url_miss(queue_db):
    from agent.subscriptions.from_kp_queue import lookup_notion_page_id_for_url

    assert lookup_notion_page_id_for_url("https://nope/", str(queue_db)) is None


# ---------------------------------------------------------------------------
# mark_consumed
# ---------------------------------------------------------------------------


def test_mark_consumed_writes_property(kp_env):
    fake_client = MagicMock()
    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import mark_consumed

        mark_consumed("page-A")

    fake_client.pages.update.assert_called_once_with(
        page_id="page-A", properties={"Consumed": {"checkbox": True}}
    )


def test_mark_consumed_swallows_errors(kp_env):
    """Notion outage → mark_consumed logs and returns; never raises."""
    fake_client = MagicMock()
    fake_client.pages.update.side_effect = httpx.ConnectError("boom")
    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import mark_consumed

        # Should not raise.
        mark_consumed("page-A")


def test_mark_consumed_no_env_is_noop(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "notion_integration_token", "")
    monkeypatch.setattr(settings, "notion_queue_db_id", "")
    monkeypatch.setattr(settings, "notion_queue_data_source_id", "")

    with patch("agent.subscriptions.from_kp_queue.NotionClient") as mock_ctor:
        from agent.subscriptions.from_kp_queue import mark_consumed

        mark_consumed("page-A")

    mock_ctor.assert_not_called()


# ---------------------------------------------------------------------------
# tools/subscriptions.py dispatch
# ---------------------------------------------------------------------------


def _make_context() -> MagicMock:
    import asyncio

    async def _wait(tasks: list) -> None:
        for t in tasks:
            try:
                await asyncio.shield(t)
            except Exception:
                pass

    ctx = MagicMock()
    ctx.session = MagicMock()
    ctx.speech_handle = MagicMock()
    ctx.speech_handle.interrupted = False
    ctx.speech_handle.wait_if_not_interrupted = _wait
    return ctx


def _make_sub_agent_result(text: str):
    from core.llm import LLMCallResult

    return LLMCallResult(
        text=text,
        model="llm/test",
        input_tokens=100,
        output_tokens=50,
        duration_ms=100.0,
    )


@pytest.mark.asyncio
async def test_fetch_subscription_dispatches_kp_queue():
    """fetch_subscription with type=kp_queue calls fetch_kp_queue_subscription."""
    with (
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "kp_queue": {
                    "label": "Knowledge Queue",
                    "type": "kp_queue",
                    "type_attrs": {"queue_db_path": "/tmp/queue.db"},
                    "speech_aliases": ["kp queue"],
                }
            },
        ),
        patch(
            "agent.tools.subscriptions.subscriptions.fetch_kp_queue_subscription",
            new_callable=AsyncMock,
            return_value="Latest 1 kp_queue items:\n\n1. Hello\n   https://x",
        ) as mock_fetch_listing,
    ):
        from agent.tools.subscriptions import fetch_subscription

        ctx = _make_context()
        result = await fetch_subscription._func(
            ctx, source="kp_queue", when="latest", topic=None
        )

    mock_fetch_listing.assert_awaited_once()
    kwargs = mock_fetch_listing.call_args.kwargs
    assert kwargs["topic"] is None
    args = mock_fetch_listing.call_args.args
    assert args[0] == "kp_queue"
    assert args[1] == "/tmp/queue.db"
    assert "Hello" in result


@pytest.mark.asyncio
async def test_fetch_subscription_item_kp_queue_cache_hit_skips_fetch(queue_db):
    """When kp's queue.db has an extracted row for the URL, fetch_and_cache
    is never called and the composed Topic Card is what we return."""
    composed_md = "# Title\n\n## Core mechanism\n\nfoo"
    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=None,
        ),
        patch("agent.tools.subscriptions.store.upsert_content_result"),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "kp_queue": {
                    "label": "Knowledge Queue",
                    "type": "kp_queue",
                    "type_attrs": {"queue_db_path": str(queue_db)},
                    "speech_aliases": ["kp queue"],
                }
            },
        ),
        patch(
            "agent.tools.subscriptions.subscriptions.try_load_cached_extraction",
            return_value=composed_md,
        ),
        patch(
            "agent.tools.subscriptions.subscriptions.lookup_notion_page_id_for_url",
            return_value="page-A",
        ),
        patch("agent.tools.subscriptions.subscriptions.mark_consumed") as mock_mark,
        patch("knowledge.fetcher.fetch_and_cache") as mock_fetch,
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Summarised."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            url="https://arxiv.org/abs/2605.00001",
            source="kp_queue",
        )

    mock_fetch.assert_not_called()
    mock_mark.assert_called_once_with("page-A")
    assert result is not None


@pytest.mark.asyncio
async def test_fetch_subscription_item_kp_queue_cache_miss_falls_through(queue_db):
    """When kp's queue.db has no extracted row for the URL, fetch_and_cache
    runs as the fallback and Consumed is still flipped on success."""
    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=None,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "kp_queue": {
                    "label": "Knowledge Queue",
                    "type": "kp_queue",
                    "type_attrs": {"queue_db_path": str(queue_db)},
                    "speech_aliases": ["kp queue"],
                }
            },
        ),
        patch(
            "agent.tools.subscriptions.subscriptions.try_load_cached_extraction",
            return_value=None,
        ),
        patch(
            "agent.tools.subscriptions.subscriptions.lookup_notion_page_id_for_url",
            return_value="page-B",
        ),
        patch("agent.tools.subscriptions.subscriptions.mark_consumed") as mock_mark,
        patch(
            "knowledge.fetcher.fetch_and_cache",
            return_value="Fetched body. " * 50,
        ) as mock_fetch,
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Summarised."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            url="https://example.com/not-extracted",
            source="kp_queue",
        )

    mock_fetch.assert_called_once()
    kwargs = mock_fetch.call_args.kwargs
    assert kwargs["source_key"] == "kp_queue"
    assert kwargs["content_origin"] == "kp_queue"
    mock_mark.assert_called_once_with("page-B")
    assert result is not None
