# tests/agent/test_tools_rss_dispatch.py
"""Tests for rss_podcast dispatch in tools/subscriptions.py fetch_listing_article.

Covers:
- With a ContentRow having secondary_url and a cfg of type rss_podcast,
  fetch_listing_article calls fetch_episode_and_cache with expected kwargs.
- With secondary_url=None, falls back to the original fetch_and_cache path.
- Existing non-podcast path is unaffected (no regression).

Patch-target notes:
  fetch_and_cache      — imported inside the function body as
                         "from knowledge.fetcher import fetch_and_cache",
                         so the effective name lives in knowledge.fetcher.
                         Patch: "knowledge.fetcher.fetch_and_cache"
  fetch_episode_and_cache — imported as
                         "from knowledge.fetcher.orchestrator import fetch_episode_and_cache",
                         so patch: "knowledge.fetcher.orchestrator.fetch_episode_and_cache"
"""

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_AUDIO_URL = "https://audio.example.com/ep1.mp3"
_YOUTUBE_URL = "https://www.youtube.com/watch?v=abc123"
_SOURCE_KEY = "test_podcast"
_CONTENT_ID = f"{_SOURCE_KEY}::{_AUDIO_URL}"

_EPISODE_DATE = date(2024, 1, 1)
_NEWSLETTER_ID = 99

# Correct patch paths for functions imported inside the function body.
_FETCH_AND_CACHE_PATCH = "knowledge.fetcher.fetch_and_cache"
_FETCH_EPISODE_PATCH = "knowledge.fetcher.orchestrator.fetch_episode_and_cache"


def _make_cached_row(*, secondary_url: str | None, content_md: str = "") -> MagicMock:
    """Build a mock ContentRow."""
    row = MagicMock()
    row.content_md = content_md
    row.title = "Episode 1"
    row.author = "Lex Fridman"
    row.content_date = _EPISODE_DATE
    row.newsletter_id = _NEWSLETTER_ID
    row.secondary_url = secondary_url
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
# Podcast dispatch — secondary_url present
# ---------------------------------------------------------------------------


class TestFetchListingArticlePodcastDispatch:
    """fetch_listing_article routes through fetch_episode_and_cache for rss_podcast."""

    @pytest.mark.asyncio
    async def test_calls_fetch_episode_and_cache_with_youtube_url(self):
        """When source is rss_podcast and secondary_url set, use fetch_episode_and_cache."""
        cached = _make_cached_row(secondary_url=_YOUTUBE_URL)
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
                    {"type": "rss_podcast", "feed_url": "https://example.com/feed"},
                ),
            ),
            patch(_FETCH_EPISODE_PATCH, return_value=transcript) as mock_episode,
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result("Key points from podcast."),
            ),
        ):
            from agent.tools.subscriptions import fetch_listing_article

            result = await fetch_listing_article._func(
                _make_context(), url=_AUDIO_URL, source_key=_SOURCE_KEY
            )

        mock_episode.assert_called_once()
        call_kwargs = mock_episode.call_args
        # First positional arg is audio_url.
        assert call_kwargs.args[0] == _AUDIO_URL
        # youtube_url kwarg must be set.
        assert call_kwargs.kwargs.get("youtube_url") == _YOUTUBE_URL
        # source_key must be propagated.
        assert call_kwargs.kwargs.get("source_key") == _SOURCE_KEY
        assert result is not None

    @pytest.mark.asyncio
    async def test_calls_fetch_episode_and_cache_youtube_url_none(self):
        """When source is rss_podcast and secondary_url=None, youtube_url=None is passed."""
        cached = _make_cached_row(secondary_url=None)
        transcript = "Audio transcript without YouTube." * 200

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
                    {"type": "rss_podcast", "feed_url": "https://example.com/feed"},
                ),
            ),
            patch(_FETCH_EPISODE_PATCH, return_value=transcript) as mock_episode,
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result("Extracted."),
            ),
        ):
            from agent.tools.subscriptions import fetch_listing_article

            await fetch_listing_article._func(
                _make_context(), url=_AUDIO_URL, source_key=_SOURCE_KEY
            )

        mock_episode.assert_called_once()
        assert mock_episode.call_args.kwargs.get("youtube_url") is None

    @pytest.mark.asyncio
    async def test_podcast_result_goes_through_extraction(self):
        """fetch_episode_and_cache result is forwarded to extract_content."""
        cached = _make_cached_row(secondary_url=_YOUTUBE_URL)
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
                    {"type": "rss_podcast", "feed_url": "https://example.com/feed"},
                ),
            ),
            patch(_FETCH_EPISODE_PATCH, return_value=transcript),
            patch(
                "agent.sub_agent.sub_agent_call",
                new_callable=AsyncMock,
                return_value=_make_sub_agent_result(extracted),
            ),
        ):
            from agent.tools.subscriptions import fetch_listing_article

            result = await fetch_listing_article._func(
                _make_context(), url=_AUDIO_URL, source_key=_SOURCE_KEY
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
        cached = _make_cached_row(secondary_url=None, content_md="")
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
                    {"type": "listing_based", "query": "from:medium"},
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
            from agent.tools.subscriptions import fetch_listing_article

            await fetch_listing_article._func(
                _make_context(), url=article_url, source_key="medium"
            )

        mock_fetch.assert_called_once()
        mock_episode.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_hit_skips_fetch_entirely(self):
        """A cache hit short-circuits both fetch_and_cache and fetch_episode_and_cache."""
        cached = _make_cached_row(
            secondary_url=None, content_md="Cached article content. " * 10
        )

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
            from agent.tools.subscriptions import fetch_listing_article

            await fetch_listing_article._func(
                _make_context(),
                url="https://example.com/art",
                source_key="medium",
            )

        mock_fetch.assert_not_called()
        mock_episode.assert_not_called()
