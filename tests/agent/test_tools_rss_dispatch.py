# tests/agent/test_tools_rss_dispatch.py
"""Tests for rss_podcast dispatch in tools/subscriptions.py fetch_subscription_item.

Covers:
- For an rss_podcast source, fetch_subscription_item calls fetch_episode_and_cache
  with the subscription's feed_url so the YT URL is re-derived at fetch time.
- Non-podcast sources still use the original fetch_and_cache path.

Patch-target notes:
  fetch_and_cache      — imported inside the function body as
                         "from knowledge.fetcher import fetch_and_cache".
                         Patch: "knowledge.fetcher.fetch_and_cache"
  fetch_episode_and_cache — imported inside the function body as
                         "from agent.subscriptions.from_rss import fetch_episode_and_cache".
                         Patch: "agent.subscriptions.from_rss.fetch_episode_and_cache"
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

# Correct patch paths for functions imported inside the function body.
_FETCH_AND_CACHE_PATCH = "knowledge.fetcher.fetch_and_cache"
_FETCH_EPISODE_PATCH = "agent.subscriptions.from_rss.fetch_episode_and_cache"


def _make_cached_row(*, content_md: str = "") -> MagicMock:
    """Build a mock ContentRow stub for an episode."""
    row = MagicMock()
    row.content_md = content_md
    row.title = "Episode 1"
    row.author = "Test Host"
    row.content_date = _EPISODE_DATE
    row.newsletter_id = _NEWSLETTER_ID
    row.url = _AUDIO_URL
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
    from agent.sub_agent import SubAgentResult

    return SubAgentResult(
        text=text,
        model="sub_agent/test",
        input_tokens=100,
        output_tokens=50,
        duration_ms=100.0,
    )


# ---------------------------------------------------------------------------
# Podcast dispatch — feed_url passed through, YT URL re-derived at fetch time
# ---------------------------------------------------------------------------


class TestFetchListingArticlePodcastDispatch:
    """fetch_subscription_item routes through fetch_episode_and_cache for rss_podcast."""

    @pytest.mark.asyncio
    async def test_calls_fetch_episode_and_cache_with_feed_url(self):
        """For an rss_podcast source, feed_url from cfg is passed through so
        fetch_episode_and_cache can re-parse the feed for a YT URL."""
        cached = _make_cached_row()
        transcript = "Transcript of the episode." * 200  # > MIN_EXTRACTION_CHARS

        with (
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value=_CONTENT_ID,
            ),
            patch(
                "agent.tools.subscriptions.store.get_content_by_id",
                return_value=cached,
            ),
            patch(
                "agent.tools.subscriptions.subscriptions.resolve",
                return_value=(
                    _SOURCE_KEY,
                    {
                        "type": "rss_podcast",
                        "type_attrs": {"feed_url": _FEED_URL},
                        "fetch_tiers": ["groq_whisper"],
                    },
                ),
            ),
            patch(_FETCH_EPISODE_PATCH, return_value=transcript) as mock_episode,
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result("Key points from podcast."),
            ),
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            result = await fetch_subscription_item._func(
                _make_context(), url=_AUDIO_URL, source=_SOURCE_KEY
            )

        mock_episode.assert_called_once()
        call_kwargs = mock_episode.call_args
        # First positional arg is audio_url.
        assert call_kwargs.args[0] == _AUDIO_URL
        # feed_url kwarg comes from cfg, not from a per-row column.
        assert call_kwargs.kwargs.get("feed_url") == _FEED_URL
        # source_key must be propagated.
        assert call_kwargs.kwargs.get("source_key") == _SOURCE_KEY
        assert result is not None

    @pytest.mark.asyncio
    async def test_podcast_result_goes_through_extraction(self):
        """fetch_episode_and_cache result is forwarded to extract_content."""
        cached = _make_cached_row()
        transcript = "Long podcast transcript content. " * 200  # > MIN_EXTRACTION_CHARS
        extracted = "Podcast key points extracted."

        with (
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value=_CONTENT_ID,
            ),
            patch(
                "agent.tools.subscriptions.store.get_content_by_id",
                return_value=cached,
            ),
            patch(
                "agent.tools.subscriptions.subscriptions.resolve",
                return_value=(
                    _SOURCE_KEY,
                    {
                        "type": "rss_podcast",
                        "type_attrs": {"feed_url": _FEED_URL},
                        "fetch_tiers": ["groq_whisper"],
                    },
                ),
            ),
            patch(_FETCH_EPISODE_PATCH, return_value=transcript),
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result(extracted),
            ),
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            result = await fetch_subscription_item._func(
                _make_context(), url=_AUDIO_URL, source=_SOURCE_KEY
            )

        assert extracted in result
        assert "[content_id:" in result
        assert "<extraction>" in result


# ---------------------------------------------------------------------------
# Non-podcast path — no regression
# ---------------------------------------------------------------------------


class TestFetchListingArticleNonPodcastPath:
    """Non-podcast sources still use the original fetch_and_cache path."""

    @pytest.mark.asyncio
    async def test_medium_source_uses_fetch_and_cache(self):
        """For source_key='medium', fetch_and_cache is called, not fetch_episode_and_cache."""
        article_url = "https://medium.com/test-article-abc123"
        content_id = f"medium::{article_url}"
        cached = _make_cached_row(content_md="")
        article_content = "Article body content. " * 200

        with (
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value=content_id,
            ),
            patch(
                "agent.tools.subscriptions.store.get_content_by_id",
                return_value=cached,
            ),
            patch(
                "agent.tools.subscriptions.subscriptions.resolve",
                return_value=(
                    "medium",
                    {
                        "type": "email_listing",
                        "type_attrs": {"query": "from:medium"},
                        "fetch_tiers": ["jina"],
                    },
                ),
            ),
            patch(_FETCH_AND_CACHE_PATCH, return_value=article_content) as mock_fetch,
            patch(_FETCH_EPISODE_PATCH, return_value="") as mock_episode,
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result("Key points."),
            ),
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            await fetch_subscription_item._func(
                _make_context(), url=article_url, source="medium"
            )

        mock_fetch.assert_called_once()
        mock_episode.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_hit_skips_fetch_entirely(self):
        """A cache hit short-circuits both fetch_and_cache and fetch_episode_and_cache."""
        cached = _make_cached_row(content_md="Cached article content. " * 10)

        with (
            patch(
                "agent.tools.subscriptions.store.make_content_id",
                return_value="medium::https://example.com/art",
            ),
            patch(
                "agent.tools.subscriptions.store.get_content_by_id",
                return_value=cached,
            ),
            patch(_FETCH_AND_CACHE_PATCH) as mock_fetch,
            patch(_FETCH_EPISODE_PATCH) as mock_episode,
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result("Extracted."),
            ),
        ):
            from agent.tools.subscriptions import fetch_subscription_item

            await fetch_subscription_item._func(
                _make_context(),
                url="https://example.com/art",
                source="medium",
            )

        mock_fetch.assert_not_called()
        mock_episode.assert_not_called()
