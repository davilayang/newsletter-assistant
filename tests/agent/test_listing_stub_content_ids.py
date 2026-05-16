"""Listing stubs carry canonical (normalised) content_ids — so a drilldown
that recomputes the content_id from the listed URL hits the persisted row.

Targets the same `make_subscription_content_id` contract used by
`fetch_subscription_item`. The pre-fix code derived the stub content_id from
the raw `item.url`, which broke cache lookups whenever the listed URL had
tracking params or arxiv pdf/abs mismatch."""

import textwrap

from unittest.mock import patch

import pytest

from agent.subscriptions._identity import make_subscription_content_id

_RSS_XML_WITH_TRACKING = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>P</title>
        <item>
          <title>Ep with utm</title>
          <pubDate>Mon, 01 Jan 2024 10:00:00 +0000</pubDate>
          <enclosure url="https://audio.example.com/ep.mp3?utm_source=feed" type="audio/mpeg" length="1"/>
        </item>
      </channel>
    </rss>
    """
)


_YT_ATOM = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
      <title>P</title>
      <entry>
        <yt:videoId>abc</yt:videoId>
        <title>Vid</title>
        <link href="https://www.youtube.com/watch?v=abc&amp;feature=share"/>
        <author><name>Host</name></author>
        <published>2024-01-01T10:00:00+00:00</published>
      </entry>
    </feed>
    """
)


@pytest.mark.asyncio
async def test_rss_listing_stub_content_id_is_canonical() -> None:
    captured: list[dict] = []

    def _capture(**kwargs):
        captured.append(kwargs)

    with (
        patch(
            "agent.subscriptions.from_rss.fetch_feed",
            return_value=_RSS_XML_WITH_TRACKING,
        ),
        patch(
            "agent.subscriptions.from_rss.store.upsert_content_stub",
            side_effect=_capture,
        ),
    ):
        from agent.subscriptions import fetch_rss_subscription

        await fetch_rss_subscription("test_podcast", "https://example.com/feed.xml")

    assert len(captured) == 1
    raw_url = "https://audio.example.com/ep.mp3?utm_source=feed"
    expected = make_subscription_content_id("test_podcast", raw_url)
    assert captured[0]["content_id"] == expected


@pytest.mark.asyncio
async def test_youtube_listing_stub_content_id_is_canonical() -> None:
    captured: list[dict] = []

    def _capture(**kwargs):
        captured.append(kwargs)

    with (
        patch(
            "agent.subscriptions.from_youtube.fetch_feed",
            return_value=_YT_ATOM,
        ),
        patch(
            "agent.subscriptions.from_youtube.store.upsert_content_stub",
            side_effect=_capture,
        ),
    ):
        from agent.subscriptions import fetch_youtube_subscription

        await fetch_youtube_subscription("yt_sub", "PLabc")

    assert len(captured) == 1
    raw_url = captured[0]["url"]
    expected = make_subscription_content_id("yt_sub", raw_url)
    assert captured[0]["content_id"] == expected
