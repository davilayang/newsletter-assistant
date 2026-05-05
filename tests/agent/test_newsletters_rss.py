# tests/agent/test_newsletters_rss.py
"""Tests for fetch_rss_subscription — flat episode listing for an RSS feed.

Covers:
- Returns a numbered listing of episodes (newest first), capped at max_results.
- topic filter is applied case-insensitively against episode titles.
- Persists one content stub per returned episode with content_origin='rss_podcast'.
- Empty / no-match cases return a user-facing message instead of failing.
"""

import textwrap

from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Fixture XML — three episodes on three different dates.
# ---------------------------------------------------------------------------

_FEED_XML = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Test Podcast</title>
        <link>https://testpodcast.com</link>
        <description>A test podcast feed.</description>

        <item>
          <title>Episode 3 — Newest</title>
          <pubDate>Wed, 03 Jan 2024 10:00:00 +0000</pubDate>
          <description>Talks about AI agents.</description>
          <enclosure url="https://audio.example.com/ep3.mp3" type="audio/mpeg" length="333"/>
        </item>

        <item>
          <title>Episode 2 — Middle</title>
          <pubDate>Tue, 02 Jan 2024 10:00:00 +0000</pubDate>
          <description>Talks about RAG systems.</description>
          <enclosure url="https://audio.example.com/ep2.mp3" type="audio/mpeg" length="222"/>
        </item>

        <item>
          <title>Episode 1 — Oldest</title>
          <pubDate>Mon, 01 Jan 2024 10:00:00 +0000</pubDate>
          <description>Talks about evals.</description>
          <enclosure url="https://audio.example.com/ep1.mp3" type="audio/mpeg" length="111"/>
        </item>
      </channel>
    </rss>
    """
)

_SOURCE_KEY = "test_podcast"
_FEED_URL = "https://testpodcast.com/feed.xml"

_FETCH_FEED_PATCH = "agent.subscriptions.from_rss.fetch_feed"
_UPSERT_STUB_PATCH = "agent.subscriptions.from_rss.store.upsert_content_stub"


# ---------------------------------------------------------------------------
# fetch_rss_subscription
# ---------------------------------------------------------------------------


class TestFetchRssSubscription:
    @pytest.mark.asyncio
    async def test_returns_numbered_listing_newest_first(self):
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch(_UPSERT_STUB_PATCH),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(_SOURCE_KEY, _FEED_URL)

        # Episodes appear in newest-first order
        ep3_pos = listing.find("Episode 3")
        ep2_pos = listing.find("Episode 2")
        ep1_pos = listing.find("Episode 1")
        assert 0 < ep3_pos < ep2_pos < ep1_pos
        # All three episodes are listed
        assert "1." in listing and "2." in listing and "3." in listing

    @pytest.mark.asyncio
    async def test_max_results_caps_listing(self):
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch(_UPSERT_STUB_PATCH),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(
                _SOURCE_KEY, _FEED_URL, max_results=2
            )

        # Newest two only
        assert "Episode 3" in listing
        assert "Episode 2" in listing
        assert "Episode 1" not in listing

    @pytest.mark.asyncio
    async def test_topic_filter_matches_substring_case_insensitive(self):
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch(_UPSERT_STUB_PATCH),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(
                _SOURCE_KEY, _FEED_URL, topic="middle"
            )

        assert "Episode 2" in listing
        assert "Episode 3" not in listing
        assert "Episode 1" not in listing

    @pytest.mark.asyncio
    async def test_persists_one_stub_per_episode_with_podcast_origin(self):
        stubs: list[dict] = []

        def _capture(**kwargs):
            stubs.append(kwargs)

        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch(_UPSERT_STUB_PATCH, side_effect=_capture),
        ):
            from agent.subscriptions import fetch_rss_subscription

            await fetch_rss_subscription(_SOURCE_KEY, _FEED_URL)

        assert len(stubs) == 3
        for stub in stubs:
            assert stub["source_key"] == _SOURCE_KEY
            assert stub["content_origin"] == "rss_podcast"

    @pytest.mark.asyncio
    async def test_no_episodes_returns_user_facing_message(self):
        empty_xml = textwrap.dedent(
            """\
            <?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0">
              <channel><title>Empty</title></channel>
            </rss>
            """
        )
        with (
            patch(_FETCH_FEED_PATCH, return_value=empty_xml),
            patch(_UPSERT_STUB_PATCH),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(_SOURCE_KEY, _FEED_URL)

        assert "No" in listing and _SOURCE_KEY in listing

    @pytest.mark.asyncio
    async def test_topic_with_no_match_returns_user_facing_message(self):
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch(_UPSERT_STUB_PATCH),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(
                _SOURCE_KEY, _FEED_URL, topic="nothing_matches"
            )

        assert "No" in listing
        assert "nothing_matches" in listing
