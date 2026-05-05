# agent/subscriptions/from_rss.py
# RSS-backed podcast sources. Fetches an RSS/Atom feed, groups episodes by
# publish date into "issues" (one issue == one date), and persists rows to the
# shared store with content_origin='podcast'.

import asyncio
import functools
import time

from collections import defaultdict
from datetime import date

import feedparser

from knowledge import store
from knowledge.fetcher.rss import fetch_feed
from knowledge.parsers.podcast_rss import find_audio_enclosure, parse_podcast_feed
from livekit.agents import ToolError


def _pub_struct_to_date(pub: time.struct_time | None) -> date | None:
    """Convert a feedparser published_parsed struct to a date, or None."""
    if pub is None:
        return None
    try:
        return date(pub.tm_year, pub.tm_mon, pub.tm_mday)
    except (ValueError, AttributeError):
        return None


async def list_podcast_episodes(
    source_key: str,
    feed_url: str,
    max_results: int = 10,
) -> list[dict[str, str]]:
    """List podcast episodes from an RSS feed, grouped by publish date.

    Returns a list of dicts in the same shape as list_emails, where each dict
    represents a date-grouped "issue":
      - message_id: "{source_key}::{iso_date}"
      - subject: "{feed label} — N episodes"
      - received_at: "" (no email equivalent)
      - date: ISO date string
      - source_key: the source key

    Args:
        source_key: Canonical source key (e.g. "lex_fridman").
        feed_url: RSS/Atom feed URL.
        max_results: Maximum number of date-grouped issues to return.

    Returns:
        List of issue dicts ordered newest date first.
    """
    loop = asyncio.get_event_loop()
    xml = await loop.run_in_executor(None, fetch_feed, feed_url)

    feed = await loop.run_in_executor(None, feedparser.parse, xml)
    feed_title: str = feed.feed.get("title", source_key)

    # Walk feed entries in feed order (newest first for most RSS feeds).
    # Build date → episode-count map, preserving first-seen date order.
    episodes_per_date: dict[date, int] = defaultdict(int)
    seen_dates: set[date] = set()
    unique_dates: list[date] = []

    for entry in feed.entries:
        if not find_audio_enclosure(entry):
            continue
        pub = entry.get("published_parsed")
        ep_date = _pub_struct_to_date(pub) or date.today()
        episodes_per_date[ep_date] += 1
        if ep_date not in seen_dates:
            seen_dates.add(ep_date)
            unique_dates.append(ep_date)

    # unique_dates is in feed order (newest first for standard RSS).
    # Sort explicitly to guarantee newest-first regardless of feed ordering.
    unique_dates.sort(reverse=True)

    results: list[dict[str, str]] = []
    for issue_date in unique_dates[:max_results]:
        n = episodes_per_date[issue_date]
        episode_word = "episode" if n == 1 else "episodes"
        results.append(
            {
                "message_id": f"{source_key}::{issue_date.isoformat()}",
                "subject": f"{feed_title} — {n} {episode_word}",
                "received_at": "",
                "date": issue_date.isoformat(),
                "source_key": source_key,
            }
        )
    return results


async def fetch_podcast_issue(
    message_id: str,
    source_key: str,
    feed_url: str,
) -> tuple[str, date | None]:
    """Fetch a podcast RSS issue (date-grouped episode listing).

    Re-fetches the feed, filters entries by the date encoded in message_id,
    writes a newsletter row and one content stub per episode, and returns a
    numbered listing string matching the format produced by _fetch_listing_email.

    Args:
        message_id: ID of the form "{source_key}::{iso_date}".
        source_key: Canonical source key.
        feed_url: RSS/Atom feed URL.

    Returns:
        Tuple of (numbered_listing_markdown, issue_date).

    Raises:
        ToolError: If message_id is malformed or no episodes found for that date.
    """
    # Decode the date from the message_id.
    try:
        _, iso_date_str = message_id.split("::", 1)
        issue_date = date.fromisoformat(iso_date_str)
    except (ValueError, IndexError) as exc:
        raise ToolError(
            f"Invalid podcast message_id format: {message_id!r}. "
            "Expected '{source_key}::{YYYY-MM-DD}'."
        ) from exc

    loop = asyncio.get_event_loop()
    xml = await loop.run_in_executor(None, fetch_feed, feed_url)

    # Parse feed twice: once with feedparser for metadata, once with our parser
    # for structured SubscriptionItemRef objects (which include youtube_url).
    feed = await loop.run_in_executor(None, feedparser.parse, xml)
    feed_title: str = feed.feed.get("title", source_key)
    all_listings = await loop.run_in_executor(None, parse_podcast_feed, xml)

    # Map audio_url → publish date using feedparser entries.
    audio_to_date: dict[str, date] = {}
    for entry in feed.entries:
        audio_url = find_audio_enclosure(entry)
        if not audio_url:
            continue
        pub = entry.get("published_parsed")
        ep_date = _pub_struct_to_date(pub) or date.today()
        audio_to_date[audio_url] = ep_date

    # Filter listings to those on issue_date.
    day_listings = [
        listing
        for listing in all_listings
        if audio_to_date.get(listing.url) == issue_date
    ]

    if not day_listings:
        raise ToolError(
            f"No podcast episodes found for {source_key} on {issue_date.isoformat()}. "
            "The feed may have changed or the date is incorrect."
        )

    # Build content_md for the newsletter row (same numbered-link format as listings).
    content_md = "\n".join(
        f"{i}. [{item.title}]({item.url})" for i, item in enumerate(day_listings, 1)
    )

    subject = f"{feed_title} — {issue_date.strftime('%d %b %Y')}"
    newsletter_id: int | None = await loop.run_in_executor(
        None,
        functools.partial(
            store.upsert_newsletter,
            source_key=source_key,
            newsletter_date=issue_date,
            subject=subject,
            content_md=content_md,
        ),
    )

    # Create content stubs for each episode.
    if newsletter_id is not None:
        for item in day_listings:
            content_id = store.make_content_id(source_key, item.url)
            _nl_id: int = newsletter_id

            def _upsert_stub(
                _content_id: str = content_id,
                _newsletter_id: int = _nl_id,
                _url: str = item.url,
                _title: str = item.title,
                _author: str = item.author,
                _secondary_url: str | None = item.youtube_url,
                _nd: date = issue_date,
            ) -> None:
                store.upsert_content_stub(
                    content_id=_content_id,
                    newsletter_id=_newsletter_id,
                    source_key=source_key,
                    content_date=_nd,
                    title=_title,
                    author=_author,
                    url=_url,
                    secondary_url=_secondary_url,
                    content_origin="podcast",
                )

            await loop.run_in_executor(None, _upsert_stub)

    # Build human-readable listing in the same format as _fetch_listing_email.
    date_str = f" ({issue_date.strftime('%a %d %b %Y')})"
    lines = [f"Found {len(day_listings)} episodes{date_str}:\n"]
    for i, item in enumerate(day_listings, 1):
        entry = f"{i}. {item.title}\n   {item.url}"
        if item.snippet:
            entry += f"\n   {item.snippet}"
        lines.append(entry)
    return "\n".join(lines), issue_date
