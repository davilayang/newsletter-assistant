# agent/subscriptions/from_rss.py
# RSS-backed subscription sources. Fetches an RSS/Atom feed, returns a flat
# list of recent episodes (no date-grouped "issue" indirection — that was
# email-shape emulation we no longer need), and persists content stubs.
#
# Episode-level fetching (for `fetch_subscription_item`) goes through the
# generic `fetch_and_cache` directly; the audio enclosure URL is the only
# fetchable surface, so no podcast-specific wrapper is needed.
#
# YouTube fetching is deliberately not handled here: if a podcast publishes
# to YouTube, configure it as `youtube_playlist` instead. `rss_podcast` is
# only for podcasts where the audio enclosure is the only fetchable surface.

import asyncio
import functools
import logging

import httpx

from knowledge import store
from knowledge.fetcher.rss import fetch_feed
from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.rss_feed import parse_rss_feed

from agent.subscriptions._identity import make_subscription_content_id
from agent.subscriptions._pagination import build_listing_header

logger = logging.getLogger(__name__)


async def fetch_rss_subscription(
    source_key: str,
    feed_url: str,
    *,
    max_results: int = 10,
    topic: str | None = None,
    default_author: str = "",
    page: int = 1,
) -> str:
    """Fetch the RSS feed, persist content stubs, and return a numbered listing
    of the latest N episodes (newest first).

    On feed-fetch failure (network error, 5xx, timeout) returns a user-facing
    message rather than raising — the LLM should speak the failure to the user
    instead of silently retrying.
    """
    if page < 1:
        page = 1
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

    total_unfiltered = len(listings)
    if topic:
        topic_lower = topic.lower()
        listings = [item for item in listings if topic_lower in item.title.lower()]
    total_matching = len(listings)

    start = (page - 1) * max_results
    end = start + max_results
    page_slice = listings[start:end]

    if not page_slice:
        if page > 1:
            suffix = f" matching {topic!r}" if topic else ""
            return (
                f"That's beyond the {source_key} feed{suffix} — "
                f"only {total_matching} episodes total."
            )
        suffix = f" matching {topic!r}" if topic else ""
        return f"No {source_key} episodes found{suffix}."

    # Persist one content stub per episode shown on this page.
    for item in page_slice:
        content_id = make_subscription_content_id(source_key, item.url)
        await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_content_stub,
                content_id=content_id,
                source_key=source_key,
                title=item.title,
                newsletter_id=None,
                author=item.author or default_author,
                url=item.url,
                content_origin="rss_podcast",
            ),
        )

    header = build_listing_header(
        source_key=source_key,
        kind="episodes",
        page=page,
        max_results=max_results,
        page_slice_len=len(page_slice),
        total_matching=total_matching,
        total_unfiltered=total_unfiltered,
        topic=topic,
    )
    lines = [header]
    for i, item in enumerate(page_slice, start + 1):
        content_id = make_subscription_content_id(source_key, item.url)
        entry = f"{i}. {item.title}\n   id: {content_id}"
        if item.snippet:
            entry += f"\n   {item.snippet}"
        lines.append(entry)
    return "\n".join(lines)
