# knowledge/parsers/youtube_playlist.py
# Parse YouTube playlist Atom feeds (the public XML feed at
# `https://www.youtube.com/feeds/videos.xml?playlist_id=<PLid>`).
#
# YT exposes the same endpoint shape for channels (`?channel_id=UC...`) — the
# parser doesn't care about the URL, only the entries' shape, so this works
# for both. Caps at 15 entries (YT's hard limit on these feeds).
#
# Pure parsing logic only; no network access, no database writes.

import logging
import time

from typing import Any

import feedparser

from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.rss_feed import strip_html

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 15  # YT caps the videos.xml feed at 15 entries
_SNIPPET_MAX_LENGTH = 280


def _video_url(entry: feedparser.util.FeedParserDict) -> str | None:
    """Return the canonical youtube.com/watch URL for an entry, or None."""
    # YT entries carry yt:videoId — prefer it for stability over the <link>.
    vid = entry.get("yt_videoid") or entry.get("yt:videoid")
    if vid:
        return f"https://www.youtube.com/watch?v={vid}"
    # Fallback: scan <link rel="alternate"> for a youtube.com/watch URL.
    for link in entry.get("links", []):
        href: str = link.get("href", "")
        if "youtube.com/watch" in href:
            return href
    return None


def parse_youtube_playlist_feed(xml: str) -> list[SubscriptionItemRef]:
    """Parse a YouTube playlist (or channel) Atom feed XML into video listings.

    Returns up to 15 SubscriptionItemRef objects in feed order (newest first
    for both playlist and channel feeds).
    """
    feed = feedparser.parse(xml)
    feed_title: str = feed.feed.get("title", "")

    # Use time.struct_time for typed sorting; fall back to epoch for undated.
    _EPOCH = time.struct_time((1970, 1, 1, 0, 0, 0, 0, 1, 0))
    entries: list[tuple[time.struct_time, Any]] = []
    for entry in feed.entries:
        if not _video_url(entry):
            continue
        pub: time.struct_time = entry.get("published_parsed") or _EPOCH
        entries.append((pub, entry))

    entries.sort(key=lambda t: t[0], reverse=True)

    listings: list[SubscriptionItemRef] = []
    for _pub, entry in entries[:_MAX_ENTRIES]:
        url = _video_url(entry)
        if not url:
            continue  # belt-and-braces; filtered above
        title: str = entry.get("title", "").strip()
        author: str = entry.get("author", "") or feed_title
        raw_summary: str = entry.get("summary", "")
        snippet = strip_html(raw_summary).strip()[:_SNIPPET_MAX_LENGTH]
        listings.append(
            SubscriptionItemRef(
                url=url,
                title=title[:200],
                author=author[:100],
                snippet=snippet,
            )
        )

    return listings
