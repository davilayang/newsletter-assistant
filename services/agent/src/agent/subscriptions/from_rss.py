# agent/subscriptions/from_rss.py
# RSS-backed subscription sources. Fetches an RSS/Atom feed, returns a flat
# list of recent episodes (no date-grouped "issue" indirection — that was
# email-shape emulation we no longer need), and persists content stubs.
#
# YouTube fetching is deliberately not handled here: if a podcast publishes
# to YouTube, configure it as `youtube_playlist` instead. `rss_podcast` is
# only for podcasts where the audio enclosure is the only fetchable surface.

import asyncio
import functools
import logging

from datetime import date

import httpx

from knowledge import store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.rss import fetch_feed
from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.rss_feed import parse_rss_feed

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
# Episode fetch — thin podcast-flavoured wrapper around fetch_and_cache.
#
# Lives here, not in knowledge/fetcher/orchestrator.py, so the
# content_origin="podcast" tagging is co-located with the rest of the
# rss_podcast source-type code. The orchestrator stays generic.
# ---------------------------------------------------------------------------


def fetch_episode_and_cache(
    audio_url: str,
    *,
    fetch_tiers: list[str],
    title: str = "",
    author: str = "",
    content_date: date | None = None,
    newsletter_id: int | None = None,
    source_key: str,
) -> str:
    """Fetch a podcast episode from its audio enclosure URL through the
    subscription's declared ``fetch_tiers``. Tags the persisted row with
    ``content_origin="podcast"``.

    There is one fetchable URL per episode (the enclosure), so the tier list
    is just an ordered fallback chain over that single URL — same shape as
    the article waterfall. In practice ``fetch_tiers`` is typically
    ``[groq_whisper]``; if a podcast has a YouTube channel, configure it as
    ``youtube_playlist`` instead.

    Returns the fetched markdown, or "" if every tier failed.
    """
    return fetch_and_cache(
        audio_url,
        source_key=source_key,
        tiers=fetch_tiers,
        content_origin="podcast",
        title=title,
        author=author,
        content_date=content_date,
        newsletter_id=newsletter_id,
    )
