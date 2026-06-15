# tests/agent/test_tools_rss_dispatch.py
"""Tests for fetch_subscription_item dispatch in tools/subscriptions.py.

Covers:
- For each source type, fetch_and_cache is called with the right
  content_origin and with tiers derived from the item's URL kind.
- Cache hits skip the fetch entirely.

Patch-target notes:
  fetch_and_cache is imported inside the function body as
      "from knowledge.fetcher import fetch_and_cache".
  Patch path: "knowledge.fetcher.fetch_and_cache".
"""

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_AUDIO_URL = "https://audio.example.com/ep1.mp3"
_SOURCE_KEY = "test_podcast"
_FEED_URL = "https://example.com/feed.xml"
_CONTENT_ID = f"{_SOURCE_KEY}::{_AUDIO_URL}"

_EPISODE_DATE = date(2024, 1, 1)
_NEWSLETTER_ID = 99

_FETCH_AND_CACHE_PATCH = "knowledge.fetcher.fetch_and_cache"


def _make_cached_row(
    *,
    content_md: str = "",
    url: str = _AUDIO_URL,
    source_key: str = _SOURCE_KEY,
) -> MagicMock:
    """Build a mock ContentRow stub for an episode."""
    row = MagicMock()
    row.content_md = content_md
    row.title = "Episode 1"
    row.author = "Test Host"
    row.content_date = _EPISODE_DATE
    row.newsletter_id = _NEWSLETTER_ID
    row.url = url
    row.source_key = source_key
    return row


def _make_context() -> MagicMock:
    """Build a minimal mock RunContext.

    wait_if_not_interrupted actually awaits every task passed to it so that
    fetch_task.result() is valid when the production code calls it.
    """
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


# ---------------------------------------------------------------------------
# Per-source-type content_origin tagging
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "src_type,type_attrs,url,expected_tiers",
    [
        # .mp3 URL → groq_whisper (NA-local; podcast not yet service-backed).
        (
            "rss_podcast",
            {"feed_url": _FEED_URL},
            _AUDIO_URL,
            ["groq_whisper"],
        ),
        # YouTube URL → service-backed; tier list empty (cascade lives in kp).
        (
            "youtube_playlist",
            {"playlist_id": "PLabc"},
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            [],
        ),
        # Generic-web URL → service-backed; tier list empty.
        (
            "email_listing",
            {"query": "from:medium"},
            "https://example.com/article-1",
            [],
        ),
        # Same for email_content (also web).
        (
            "email_content",
            {"query": "from:thebatch"},
            "https://example.com/full-issue",
            [],
        ),
    ],
)
@pytest.mark.asyncio
async def test_fetch_subscription_item_tags_content_origin_per_source_type(
    src_type: str,
    type_attrs: dict,
    url: str,
    expected_tiers: list[str],
) -> None:
    """fetch_and_cache is called with content_origin == cfg['type']. Tier
    list is derived from the URL kind via tiers_for_url() — subscription cfg
    no longer carries a tier list."""
    cached = _make_cached_row(url=url)
    fetched = "Body content. " * 200

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=cached,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                _SOURCE_KEY: {
                    "type": src_type,
                    "type_attrs": type_attrs,
                }
            },
        ),
        patch(_FETCH_AND_CACHE_PATCH, return_value=fetched) as mock_fetch,
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Key points."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), content_id=_CONTENT_ID
        )

    mock_fetch.assert_called_once()
    kwargs = mock_fetch.call_args.kwargs
    assert mock_fetch.call_args.args[0] == url
    assert kwargs["tiers"] == expected_tiers
    assert kwargs["content_origin"] == src_type
    assert kwargs["source_key"] == _SOURCE_KEY
    assert result is not None


# ---------------------------------------------------------------------------
# URL-kind dispatch in an aggregator subscription
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected_tiers",
    [
        # Aggregator subscriptions (TLDR-style) link to many domains —
        # URL-kind dispatch routes each item through the right specialised
        # chain. Production case 2026-05-15: TLDR digest linked to medium.com,
        # mediumapi tier never ran because the (then-defunct) subscription
        # tier list shadowed the URL-kind dispatch.
        # Service-backed kinds (medium/arxiv/youtube/pdf/web) → empty tier list;
        # the orchestrator dispatches the URL to kp's fetcher service.
        ("https://medium.com/data-science-at-microsoft/x", []),
        ("https://arxiv.org/abs/2605.08538", []),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", []),
        # NA-local kind: podcast still cascades through groq_whisper locally.
        ("https://feed.example.com/episode-1.mp3", ["groq_whisper"]),
        # Generic web URL is service-backed.
        ("https://generic-blog.example/post", []),
    ],
)
@pytest.mark.asyncio
async def test_aggregator_subscription_routes_by_url_kind(
    url: str,
    expected_tiers: list[str],
) -> None:
    """When a subscription aggregates links from many domains (TLDR digest),
    each item's URL kind selects the tier chain."""
    cached = _make_cached_row(url=url, source_key="tldr_data")

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=cached,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "tldr_data": {
                    "type": "email_listing",
                    "type_attrs": {"query": "from:tldr"},
                }
            },
        ),
        patch(_FETCH_AND_CACHE_PATCH, return_value="body") as mock_fetch,
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Extracted."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        await fetch_subscription_item._func(
            _make_context(), content_id="tldr_data::" + url
        )

    assert mock_fetch.call_args.kwargs["tiers"] == expected_tiers


@pytest.mark.asyncio
async def test_cache_hit_skips_fetch_entirely() -> None:
    """A cache hit short-circuits fetch_and_cache."""
    cached = _make_cached_row(
        content_md="Cached article content. " * 10,
        url="https://example.com/art",
        source_key="medium",
    )

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=cached,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {"medium": {"type": "email_listing", "type_attrs": {"query": "x"}}},
        ),
        patch("agent.tools.subscriptions.store.touch_content"),
        patch(_FETCH_AND_CACHE_PATCH) as mock_fetch,
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Extracted."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        await fetch_subscription_item._func(
            _make_context(),
            content_id="medium::https://example.com/art",
        )

    mock_fetch.assert_not_called()


@pytest.mark.asyncio
async def test_cache_hit_touches_cached_row() -> None:
    cached = _make_cached_row(
        content_md="Cached article content. " * 10,
        url="https://example.com/art",
        source_key="medium",
    )
    cached.content_id = "medium::https://example.com/art"

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=cached,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {"medium": {"type": "email_listing", "type_attrs": {"query": "x"}}},
        ),
        patch("agent.tools.subscriptions.store.touch_content") as mock_touch,
        patch(_FETCH_AND_CACHE_PATCH) as mock_fetch,
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Extracted."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        await fetch_subscription_item._func(
            _make_context(),
            content_id="medium::https://example.com/art",
        )

    mock_touch.assert_called_once_with(cached.content_id)
    mock_fetch.assert_not_called()
