# knowledge/parsers/rss_feed.py
# Parse RSS/Atom feeds (currently tuned for podcast feeds with audio enclosures). — extract episode listings.
# Also exposes `fetch_feed` — a tiny HTTP wrapper to GET the feed XML — for
# callers (subscription drilldowns) that need both the fetch and the parse.

import logging
import re
import time

from html.parser import HTMLParser
from typing import Any

import feedparser
import httpx

from knowledge.parsers.data_models import SubscriptionItemRef

logger = logging.getLogger(__name__)

_MAX_EPISODES = 20
_SNIPPET_MAX_LENGTH = 280
_USER_AGENT = "Mozilla/5.0 (compatible; FeedFetcher)"


def fetch_feed(feed_url: str, *, timeout: float = 10.0) -> str:
    """Fetch an RSS/Atom feed and return the raw XML string.

    Raises ``httpx.HTTPError`` on transport failures and
    ``httpx.HTTPStatusError`` on non-2xx responses.
    """
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        resp = client.get(feed_url, headers={"User-Agent": _USER_AGENT})
        resp.raise_for_status()
        return resp.text


# Audio MIME type prefix or common audio file extensions.
_AUDIO_MIME_RE = re.compile(r"^audio/", re.IGNORECASE)
_AUDIO_EXT_RE = re.compile(r"\.(mp3|m4a|wav|opus|ogg)(?:\?|$)", re.IGNORECASE)


class _HTMLStripper(HTMLParser):
    """Minimal HTML-to-plaintext stripper that avoids a BS4 dependency here."""

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        return " ".join(self._parts)


def strip_html(html: str) -> str:
    """Return plain text extracted from an HTML string."""
    stripper = _HTMLStripper()
    try:
        stripper.feed(html)
        return stripper.get_text()
    except Exception:
        # Malformed HTML — return a best-effort strip.
        return re.sub(r"<[^>]+>", " ", html)


def find_audio_enclosure(entry: feedparser.util.FeedParserDict) -> str | None:
    """Return the href of the first audio enclosure in an RSS entry, or None."""
    for enc in entry.get("enclosures", []):
        href: str = enc.get("href", "") or enc.get("url", "")
        mime: str = enc.get("type", "")
        if _AUDIO_MIME_RE.match(mime) or _AUDIO_EXT_RE.search(href):
            return href
    return None


def parse_rss_feed(xml: str) -> list[SubscriptionItemRef]:
    """Parse a podcast RSS/Atom feed XML string into a list of episode Listings.

    Args:
        xml: Raw XML string of the RSS/Atom feed.

    Returns:
        Up to 20 SubscriptionItemRef objects sorted by publish date descending.
        Entries without an audio enclosure are skipped.
    """
    feed = feedparser.parse(xml)
    feed_title: str = feed.feed.get("title", "")

    # Use time.struct_time for typed sorting; fall back to epoch for undated entries.
    _EPOCH = time.struct_time((1970, 1, 1, 0, 0, 0, 0, 1, 0))
    episodes: list[tuple[time.struct_time, Any]] = []
    for entry in feed.entries:
        audio_url = find_audio_enclosure(entry)
        if not audio_url:
            continue

        pub: time.struct_time = entry.get("published_parsed") or _EPOCH
        episodes.append((pub, entry))

    # Sort by publish_parsed descending — undated entries (epoch) sort last.
    episodes.sort(key=lambda t: t[0], reverse=True)

    listings: list[SubscriptionItemRef] = []
    for _pub, entry in episodes[:_MAX_EPISODES]:
        audio_url = find_audio_enclosure(entry)
        if not audio_url:
            continue  # shouldn't happen after the filter above

        title: str = entry.get("title", "").strip()
        author: str = entry.get("author", "") or feed_title
        raw_summary: str = entry.get("summary", "")
        snippet = strip_html(raw_summary).strip()[:_SNIPPET_MAX_LENGTH]

        listings.append(
            SubscriptionItemRef(
                url=audio_url,
                title=title[:200],
                author=author[:100],
                snippet=snippet,
            )
        )

    return listings
