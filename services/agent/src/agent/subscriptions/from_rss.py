# agent/subscriptions/from_rss.py
# RSS-backed subscription sources. Fetches an RSS/Atom feed, returns a flat
# list of recent episodes (no date-grouped "issue" indirection — that was
# email-shape emulation we no longer need), and persists content stubs.

import asyncio
import functools
import logging

from datetime import date

import feedparser
import httpx

from knowledge import store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.orchestrator import normalize_url
from knowledge.fetcher.rss import fetch_feed
from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.rss_feed import (
    find_audio_enclosure,
    find_youtube_url,
    parse_rss_feed,
)

logger = logging.getLogger(__name__)


async def fetch_rss_subscription(
    source_key: str,
    feed_url: str,
    *,
    max_results: int = 10,
    topic: str | None = None,
) -> str:
    """Fetch the RSS feed, persist content stubs, and return a numbered listing
    of the latest N episodes (newest first).

    On feed-fetch failure (network error, 5xx, timeout) returns a user-facing
    message rather than raising — the LLM should speak the failure to the user
    instead of silently retrying.
    """
    loop = asyncio.get_event_loop()
    try:
        xml = await loop.run_in_executor(None, fetch_feed, feed_url)
    except (httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("fetch_rss_subscription: feed fetch failed: %s", exc)
        return (
            f"Couldn't reach the {source_key} feed right now "
            "(network error or rate-limit). Try again in a minute."
        )

    listings: list[SubscriptionItemRef] = await loop.run_in_executor(
        None, parse_rss_feed, xml
    )

    if topic:
        topic_lower = topic.lower()
        listings = [item for item in listings if topic_lower in item.title.lower()]

    listings = listings[:max_results]
    if not listings:
        suffix = f" matching {topic!r}" if topic else ""
        return f"No {source_key} episodes found{suffix}."

    # Persist one content stub per episode. No newsletter row — RSS doesn't
    # have the email-issue concept; the listing's date range is implicit.
    for item in listings:
        content_id = store.make_content_id(source_key, item.url)
        await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_content_stub,
                content_id=content_id,
                source_key=source_key,
                title=item.title,
                newsletter_id=None,
                author=item.author,
                url=item.url,
                content_origin="podcast",
            ),
        )

    lines = [f"Latest {len(listings)} {source_key} episodes:\n"]
    for i, item in enumerate(listings, 1):
        entry = f"{i}. {item.title}\n   {item.url}"
        if item.snippet:
            entry += f"\n   {item.snippet}"
        lines.append(entry)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Episode fetch — podcast-RSS-specific orchestration.
#
# Lives here, not in knowledge/fetcher/orchestrator.py, because the
# YT-first-then-Whisper policy and the feed re-parse are subscription-type
# knowledge. The orchestrator stays generic ("given a URL, route through
# tiers and persist"); this module knows about RSS feeds and podcasts.
# ---------------------------------------------------------------------------


def _find_youtube_url_in_feed(feed_url: str, audio_url: str) -> str | None:
    """Re-parse the RSS feed and return the YouTube URL embedded in the
    matching episode's show notes, or None.

    Done at fetch time rather than persisted on the row — the YT link may
    appear/disappear/change between feed updates and we'd rather refetch than
    serve a stale value. Failures (network, parse, no match) return None and
    let the caller fall through to Whisper.
    """
    try:
        xml = fetch_feed(feed_url)
        feed = feedparser.parse(xml)
    except Exception as exc:
        logger.warning("feed re-parse failed for %s: %s", feed_url, exc)
        return None

    target = normalize_url(audio_url)
    for entry in feed.entries:
        enc = find_audio_enclosure(entry)
        if enc and normalize_url(enc) == target:
            return find_youtube_url(entry)
    return None


def fetch_episode_and_cache(
    audio_url: str,
    *,
    feed_url: str | None = None,
    title: str = "",
    author: str = "",
    content_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str,
) -> str:
    """Fetch a podcast episode, preferring YouTube captions over Whisper when
    the show notes carry a YouTube link.

    The content row is always keyed by ``audio_url`` regardless of which tier
    succeeds, so YouTube and Whisper attempts share a single DB row.

    Fetch strategy:
    1. If ``feed_url`` is given, re-parse the feed to find a YouTube URL in
       this episode's show notes and try ``youtube_captions`` first.
    2. Otherwise (or on YT failure / no YT link), fall back to ``groq_whisper``
       on the audio enclosure.

    Returns the fetched markdown, or "" if every tier failed. A failure here
    is *not* swallowed silently — the caller (agent tool) should report the
    rate-limit / network failure to the user.
    """
    pinned_id = store.make_content_id(source_key, audio_url)

    if feed_url:
        youtube_url = _find_youtube_url_in_feed(feed_url, audio_url)
        if youtube_url:
            result = fetch_and_cache(
                youtube_url,
                source_key=source_key,
                tier_key="youtube",
                content_origin="podcast",
                content_id=pinned_id,
                title=title,
                author=author,
                content_date=content_date,
                newsletter_id=newsletter_id,
            )
            if result:
                return result

    # No YT URL found, or YT tier returned empty — fall back to Whisper.
    return fetch_and_cache(
        audio_url,
        source_key=source_key,
        tier_key="podcast",
        content_origin="podcast",
        content_id=pinned_id,
        title=title,
        author=author,
        content_date=content_date,
        newsletter_id=newsletter_id,
    )
