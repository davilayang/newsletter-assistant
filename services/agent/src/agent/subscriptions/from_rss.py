# agent/subscriptions/from_rss.py
# RSS-backed subscription sources. Fetches an RSS/Atom feed, returns a flat
# list of recent episodes (no date-grouped "issue" indirection — that was
# email-shape emulation we no longer need), and persists content stubs.

import asyncio
import functools

from datetime import date

from knowledge import store
from knowledge.fetcher.rss import fetch_feed
from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.rss_feed import parse_rss_feed


async def fetch_rss_subscription(
    source_key: str,
    feed_url: str,
    *,
    max_results: int = 10,
    topic: str | None = None,
) -> str:
    """Fetch the RSS feed, persist content stubs, and return a numbered listing
    of the latest N episodes (newest first).

    Args:
        source_key: Subscription key (e.g. "super_data_science").
        feed_url: RSS/Atom feed URL.
        max_results: Maximum episodes to include in the listing.
        topic: Optional case-insensitive substring match against episode titles.

    Returns:
        Numbered episode listing as a markdown string. Empty list message when
        the feed has no episodes (or no matching ones for ``topic``).
    """
    loop = asyncio.get_event_loop()
    xml = await loop.run_in_executor(None, fetch_feed, feed_url)
    listings: list[SubscriptionItemRef] = await loop.run_in_executor(
        None, parse_rss_feed, xml
    )

    if topic:
        topic_lower = topic.lower()
        listings = [item for item in listings if topic_lower in item.title.lower()]

    listings = listings[:max_results]
    if not listings:
        return f"No {source_key} episodes found{' matching ' + repr(topic) if topic else ''}."

    # Persist a content stub per episode. No newsletter row — RSS doesn't have
    # the email-issue concept, the listing's date range is implicit.
    for item in listings:
        content_id = store.make_content_id(source_key, item.url)
        await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_content_stub,
                content_id=content_id,
                source_key=source_key,
                title=item.title,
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


# Type re-export for callers
__all__ = ["fetch_rss_subscription", "date"]
