# tests/agent/test_newsletters_rss.py
"""Tests for the podcast RSS path in agent/newsletters.py.

Covers:
- list_podcast_episodes: returns one IssueMeta per publish date, newest-first,
  with message_id = f"{source_key}::{iso_date}".
- fetch_podcast_issue: writes newsletter row + content stubs with
  secondary_url/content_origin='podcast', returns numbered listing string.
"""

import textwrap

from datetime import date
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Fixture XML — two episodes on two different dates, one with a YouTube link.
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
          <title>Episode 2 — With YouTube</title>
          <pubDate>Mon, 01 Jan 2024 10:00:00 +0000</pubDate>
          <description>Check the YouTube video: https://www.youtube.com/watch?v=abc123</description>
          <enclosure url="https://audio.example.com/ep2.mp3" type="audio/mpeg" length="12345678"/>
        </item>

        <item>
          <title>Episode 1 — Audio Only</title>
          <pubDate>Sun, 31 Dec 2023 10:00:00 +0000</pubDate>
          <description>No YouTube link here.</description>
          <enclosure url="https://audio.example.com/ep1.mp3" type="audio/mpeg" length="9876543"/>
        </item>
      </channel>
    </rss>
    """
)

_SOURCE_KEY = "test_podcast"
_FEED_URL = "https://testpodcast.com/feed.xml"

_DATE_EP2 = date(2024, 1, 1)
_DATE_EP1 = date(2023, 12, 31)

# Patch target: agent.subscriptions.from_rss imports fetch_feed at module
# level via "from knowledge.fetcher.rss import fetch_feed", so the bound name
# lives in the from_rss submodule's namespace.
_FETCH_FEED_PATCH = "agent.subscriptions.from_rss.fetch_feed"


# ---------------------------------------------------------------------------
# list_podcast_episodes
# ---------------------------------------------------------------------------


class TestListPodcastEpisodes:
    """Unit tests for list_podcast_episodes()."""

    @pytest.mark.asyncio
    async def test_returns_one_issue_per_date(self):
        """One IssueMeta dict per distinct publish date, newest first."""
        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL)

        # Two distinct dates → two issues.
        assert len(issues) == 2
        # Newest first.
        assert issues[0]["date"] == _DATE_EP2.isoformat()
        assert issues[1]["date"] == _DATE_EP1.isoformat()

    @pytest.mark.asyncio
    async def test_message_id_format(self):
        """message_id must follow the '{source_key}::{iso_date}' pattern."""
        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL)

        assert issues[0]["message_id"] == f"{_SOURCE_KEY}::{_DATE_EP2.isoformat()}"
        assert issues[1]["message_id"] == f"{_SOURCE_KEY}::{_DATE_EP1.isoformat()}"

    @pytest.mark.asyncio
    async def test_subject_contains_feed_title_and_count(self):
        """subject should include the feed title and episode count."""
        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL)

        # Each date has exactly 1 episode in the fixture.
        assert "Test Podcast" in issues[0]["subject"]
        assert "1 episode" in issues[0]["subject"]

    @pytest.mark.asyncio
    async def test_source_key_propagated(self):
        """source_key must be carried through into every returned dict."""
        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL)

        for issue in issues:
            assert issue["source_key"] == _SOURCE_KEY

    @pytest.mark.asyncio
    async def test_received_at_is_empty_string(self):
        """received_at must be empty string (no Gmail equivalent)."""
        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL)

        for issue in issues:
            assert issue["received_at"] == ""

    @pytest.mark.asyncio
    async def test_max_results_respected(self):
        """max_results caps the number of returned issues."""
        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL, max_results=1)

        assert len(issues) == 1
        # Should be the newest date.
        assert issues[0]["date"] == _DATE_EP2.isoformat()

    @pytest.mark.asyncio
    async def test_empty_feed_returns_empty_list(self):
        """An empty feed (no enclosures) returns an empty list."""
        empty_xml = textwrap.dedent(
            """\
            <?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0">
              <channel>
                <title>Empty Podcast</title>
              </channel>
            </rss>
            """
        )
        with patch(_FETCH_FEED_PATCH, return_value=empty_xml):
            from agent.subscriptions import list_podcast_episodes

            issues = await list_podcast_episodes(_SOURCE_KEY, _FEED_URL)

        assert issues == []


# ---------------------------------------------------------------------------
# fetch_podcast_issue
# ---------------------------------------------------------------------------


class TestFetchPodcastIssue:
    """Unit tests for fetch_podcast_issue()."""

    def _make_store_mocks(self):
        """Return patched store functions that record calls."""
        upserted_newsletters: list[dict] = []
        upserted_stubs: list[dict] = []

        def fake_upsert_newsletter(**kwargs):
            upserted_newsletters.append(kwargs)
            return 42  # newsletter_id

        def fake_upsert_stub(**kwargs):
            upserted_stubs.append(kwargs)

        return (
            fake_upsert_newsletter,
            fake_upsert_stub,
            upserted_newsletters,
            upserted_stubs,
        )

    @pytest.mark.asyncio
    async def test_returns_numbered_listing_and_date(self):
        """fetch_podcast_issue returns (numbered_listing_md, issue_date)."""
        fake_nl, fake_stub, _, _ = self._make_store_mocks()
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch("agent.subscriptions.from_rss.store.upsert_newsletter", fake_nl),
            patch(
                "agent.subscriptions.from_rss.store.upsert_content_stub",
                fake_stub,
            ),
        ):
            from agent.subscriptions import fetch_podcast_issue

            message_id = f"{_SOURCE_KEY}::{_DATE_EP2.isoformat()}"
            listing_md, issue_date = await fetch_podcast_issue(
                message_id, _SOURCE_KEY, _FEED_URL
            )

        assert issue_date == _DATE_EP2
        assert "1." in listing_md
        assert "Episode 2" in listing_md
        assert "ep2.mp3" in listing_md

    @pytest.mark.asyncio
    async def test_writes_newsletter_row(self):
        """A newsletter row is upserted with correct source_key and date."""
        fake_nl, fake_stub, nl_calls, _ = self._make_store_mocks()
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch("agent.subscriptions.from_rss.store.upsert_newsletter", fake_nl),
            patch(
                "agent.subscriptions.from_rss.store.upsert_content_stub",
                fake_stub,
            ),
        ):
            from agent.subscriptions import fetch_podcast_issue

            message_id = f"{_SOURCE_KEY}::{_DATE_EP2.isoformat()}"
            await fetch_podcast_issue(message_id, _SOURCE_KEY, _FEED_URL)

        assert len(nl_calls) == 1
        assert nl_calls[0]["source_key"] == _SOURCE_KEY
        assert nl_calls[0]["newsletter_date"] == _DATE_EP2

    @pytest.mark.asyncio
    async def test_writes_content_stub_with_podcast_origin(self):
        """Content stubs must have content_origin='podcast'."""
        fake_nl, fake_stub, _, stub_calls = self._make_store_mocks()
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch("agent.subscriptions.from_rss.store.upsert_newsletter", fake_nl),
            patch(
                "agent.subscriptions.from_rss.store.upsert_content_stub",
                fake_stub,
            ),
        ):
            from agent.subscriptions import fetch_podcast_issue

            message_id = f"{_SOURCE_KEY}::{_DATE_EP2.isoformat()}"
            await fetch_podcast_issue(message_id, _SOURCE_KEY, _FEED_URL)

        assert len(stub_calls) == 1
        stub = stub_calls[0]
        assert stub["content_origin"] == "podcast"
        assert stub["url"] == "https://audio.example.com/ep2.mp3"

    @pytest.mark.asyncio
    async def test_writes_secondary_url_when_youtube_present(self):
        """Content stub must carry secondary_url when episode has a YouTube link."""
        fake_nl, fake_stub, _, stub_calls = self._make_store_mocks()
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch("agent.subscriptions.from_rss.store.upsert_newsletter", fake_nl),
            patch(
                "agent.subscriptions.from_rss.store.upsert_content_stub",
                fake_stub,
            ),
        ):
            from agent.subscriptions import fetch_podcast_issue

            # Episode 2 (2024-01-01) has a YouTube link.
            message_id = f"{_SOURCE_KEY}::{_DATE_EP2.isoformat()}"
            await fetch_podcast_issue(message_id, _SOURCE_KEY, _FEED_URL)

        assert len(stub_calls) == 1
        assert stub_calls[0]["secondary_url"] is not None
        assert "youtube.com" in stub_calls[0]["secondary_url"]

    @pytest.mark.asyncio
    async def test_secondary_url_none_when_no_youtube(self):
        """secondary_url must be None when episode has no YouTube link."""
        fake_nl, fake_stub, _, stub_calls = self._make_store_mocks()
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch("agent.subscriptions.from_rss.store.upsert_newsletter", fake_nl),
            patch(
                "agent.subscriptions.from_rss.store.upsert_content_stub",
                fake_stub,
            ),
        ):
            from agent.subscriptions import fetch_podcast_issue

            # Episode 1 (2023-12-31) has no YouTube link.
            message_id = f"{_SOURCE_KEY}::{_DATE_EP1.isoformat()}"
            await fetch_podcast_issue(message_id, _SOURCE_KEY, _FEED_URL)

        assert len(stub_calls) == 1
        assert stub_calls[0]["secondary_url"] is None

    @pytest.mark.asyncio
    async def test_raises_tool_error_on_bad_message_id(self):
        """A malformed message_id raises ToolError."""
        from livekit.agents import ToolError

        with patch(_FETCH_FEED_PATCH, return_value=_FEED_XML):
            from agent.subscriptions import fetch_podcast_issue

            with pytest.raises(ToolError, match="Invalid podcast message_id"):
                await fetch_podcast_issue("not-a-valid-id", _SOURCE_KEY, _FEED_URL)

    @pytest.mark.asyncio
    async def test_raises_tool_error_when_no_episodes_on_date(self):
        """ToolError raised when message_id encodes a date with no episodes."""
        from livekit.agents import ToolError

        fake_nl, fake_stub, _, _ = self._make_store_mocks()
        with (
            patch(_FETCH_FEED_PATCH, return_value=_FEED_XML),
            patch("agent.subscriptions.from_rss.store.upsert_newsletter", fake_nl),
            patch(
                "agent.subscriptions.from_rss.store.upsert_content_stub",
                fake_stub,
            ),
        ):
            from agent.subscriptions import fetch_podcast_issue

            message_id = f"{_SOURCE_KEY}::2000-01-01"
            with pytest.raises(ToolError, match="No podcast episodes found"):
                await fetch_podcast_issue(message_id, _SOURCE_KEY, _FEED_URL)
