from unittest.mock import MagicMock, patch

import pytest

from core.registry import _validate_entry

# ---------------------------------------------------------------------------
# Registry validation
# ---------------------------------------------------------------------------


def _make_raw(extra: dict | None = None) -> dict:
    base = {
        "type": "email_content",
        "label": "Test Newsletter",
        "speech_aliases": ["test"],
        "type_attrs": {"query": "from:test@example.com"},
    }
    return {**base, **(extra or {})}


def test_registry_accepts_default_author() -> None:
    result = _validate_entry("test", _make_raw({"default_author": "DeepLearning.AI"}))
    assert result["default_author"] == "DeepLearning.AI"


def test_registry_default_author_absent_gives_empty_string_via_get() -> None:
    result = _validate_entry("test", _make_raw())
    assert result.get("default_author", "") == ""


def test_registry_rejects_non_string_default_author() -> None:
    with pytest.raises(ValueError, match="'default_author' must be a string"):
        _validate_entry("test", _make_raw({"default_author": 123}))


# ---------------------------------------------------------------------------
# from_email: default_author threaded to upsert_content_stub
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_from_email_passes_default_author_to_upsert_stub() -> None:
    """email_listing path: default_author reaches upsert_content_stub."""
    from agent.subscriptions.from_email import _fetch_email_listing

    html = "<html><body></body></html>"
    cfg = _make_raw({"default_author": "The Batch", "type": "email_listing"})

    listing_item = MagicMock()
    listing_item.title = "Episode 1"
    listing_item.url = "https://example.com/ep1"
    listing_item.author = ""
    listing_item.snippet = ""

    with (
        patch(
            "agent.subscriptions.from_email._LISTING_PARSERS",
            {"test_src": lambda _html: [listing_item]},
        ),
        patch("agent.subscriptions.from_email.store.upsert_newsletter", return_value=1),
        patch("agent.subscriptions.from_email.store.upsert_content_stub") as mock_stub,
    ):
        from datetime import date

        await _fetch_email_listing(html, "test_src", date(2026, 5, 16), {}, cfg)

    mock_stub.assert_called_once()
    assert mock_stub.call_args.kwargs["author"] == "The Batch"


# ---------------------------------------------------------------------------
# from_email: tier-discovered author wins over default
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tier_discovered_author_wins_over_default() -> None:
    """When upsert_content_stub is called with a tier-discovered author,
    the explicit author wins — the default is only a fallback."""
    from agent.subscriptions.from_email import _fetch_email_listing

    html = "<html><body></body></html>"
    cfg = _make_raw({"default_author": "Default Author", "type": "email_listing"})

    listing_item = MagicMock()
    listing_item.title = "Episode 1"
    listing_item.url = "https://example.com/ep1"
    listing_item.author = "Tier Author"  # parser already found an author
    listing_item.snippet = ""

    with (
        patch(
            "agent.subscriptions.from_email._LISTING_PARSERS",
            {"test_src": lambda _html: [listing_item]},
        ),
        patch("agent.subscriptions.from_email.store.upsert_newsletter", return_value=1),
        patch("agent.subscriptions.from_email.store.upsert_content_stub") as mock_stub,
    ):
        from datetime import date

        await _fetch_email_listing(html, "test_src", date(2026, 5, 16), {}, cfg)

    assert mock_stub.call_args.kwargs["author"] == "Tier Author"


# ---------------------------------------------------------------------------
# from_email: default_author threaded to upsert_content_result (email_content path)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_from_email_content_passes_default_author_to_upsert_result() -> None:
    """email_content path (e.g. the_batch): default_author reaches upsert_content_result."""
    from datetime import date

    from agent.subscriptions.from_email import _fetch_email_content

    cfg = _make_raw({"default_author": "DeepLearning.AI", "type": "email_content"})

    with (
        patch("agent.subscriptions.from_email.extract_web_view_url", return_value=None),
        patch(
            "agent.subscriptions.from_email.parse_the_batch_html",
            return_value="# The Batch\n\n" + "x" * 500,
        ),
        patch("agent.subscriptions.from_email.store.upsert_newsletter", return_value=1),
        patch(
            "agent.subscriptions.from_email.store.upsert_content_result"
        ) as mock_result,
    ):
        await _fetch_email_content(
            "<html/>",
            "the_batch",
            date(2026, 5, 16),
            {"subject": "The Batch — May 16"},
            cfg,
        )

    mock_result.assert_called_once()
    assert mock_result.call_args.kwargs["author"] == "DeepLearning.AI"


# ---------------------------------------------------------------------------
# from_rss: default_author threaded to upsert_content_stub
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_from_rss_passes_default_author_to_upsert_stub() -> None:
    from agent.subscriptions.from_rss import fetch_rss_subscription

    listing_item = MagicMock()
    listing_item.title = "Episode 1"
    listing_item.url = "https://example.com/ep1"
    listing_item.author = ""
    listing_item.snippet = ""

    with (
        patch(
            "agent.subscriptions.from_rss.fetch_feed",
            return_value="<xml/>",
        ),
        patch(
            "agent.subscriptions.from_rss.parse_rss_feed",
            return_value=[listing_item],
        ),
        patch("agent.subscriptions.from_rss.store.upsert_content_stub") as mock_stub,
    ):
        await fetch_rss_subscription(
            "test_src",
            "https://feed.example.com/rss",
            default_author="RSS Default",
        )

    mock_stub.assert_called_once()
    assert mock_stub.call_args.kwargs["author"] == "RSS Default"


# ---------------------------------------------------------------------------
# from_youtube: default_author threaded to upsert_content_stub
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_from_youtube_passes_default_author_to_upsert_stub() -> None:
    from agent.subscriptions.from_youtube import fetch_youtube_subscription

    listing_item = MagicMock()
    listing_item.title = "Video 1"
    listing_item.url = "https://youtube.com/watch?v=abc"
    listing_item.author = ""
    listing_item.snippet = ""

    with (
        patch(
            "agent.subscriptions.from_youtube.fetch_feed",
            return_value="<xml/>",
        ),
        patch(
            "agent.subscriptions.from_youtube.parse_youtube_playlist_feed",
            return_value=[listing_item],
        ),
        patch(
            "agent.subscriptions.from_youtube.store.upsert_content_stub"
        ) as mock_stub,
    ):
        await fetch_youtube_subscription(
            "test_src",
            "PLabc123",
            default_author="YouTube Default",
        )

    mock_stub.assert_called_once()
    assert mock_stub.call_args.kwargs["author"] == "YouTube Default"
