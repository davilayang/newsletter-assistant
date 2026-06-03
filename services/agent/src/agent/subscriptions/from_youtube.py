# agent/subscriptions/from_youtube.py
# YouTube-playlist subscription source. Lists videos via the public Atom
# feed at https://www.youtube.com/feeds/videos.xml?playlist_id=<PLid>.
#
# Default fetch tier for this source type is `youtube_captions` — videos
# without captions return an empty result that fetch_subscription_item
# surfaces to the user as a "couldn't fetch" message.

import asyncio
import functools
import logging

import httpx

from knowledge import store
from knowledge.fetcher.rss import fetch_feed
from knowledge.parsers.data_models import SubscriptionItemRef
from knowledge.parsers.youtube_playlist import parse_youtube_playlist_feed

from agent.subscriptions._identity import make_subscription_content_id

logger = logging.getLogger(__name__)


def _playlist_feed_url(playlist_id: str) -> str:
    return f"https://www.youtube.com/feeds/videos.xml?playlist_id={playlist_id}"


async def fetch_youtube_subscription(
    source_key: str,
    playlist_id: str,
    *,
    max_results: int = 15,
    topic: str | None = None,
    default_author: str = "",
) -> str:
    """Fetch the YouTube playlist Atom feed, persist content stubs, and
    return a numbered listing of recent videos (newest first).

    On feed-fetch failure (network error, 5xx, timeout) returns a user-facing
    message rather than raising — the LLM should speak the failure to the user
    instead of silently retrying.
    """
    loop = asyncio.get_event_loop()
    feed_url = _playlist_feed_url(playlist_id)
    try:
        xml = await loop.run_in_executor(None, fetch_feed, feed_url)
    except (httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("fetch_youtube_subscription: feed fetch failed: %s", exc)
        return (
            f"Couldn't reach the {source_key} YouTube feed right now "
            "(network error or rate-limit). Try again in a minute."
        )

    listings: list[SubscriptionItemRef] = await loop.run_in_executor(
        None, parse_youtube_playlist_feed, xml
    )

    total_unfiltered = len(listings)
    if topic:
        topic_lower = topic.lower()
        listings = [item for item in listings if topic_lower in item.title.lower()]
    total_matching = len(listings)
    listings = listings[:max_results]
    if not listings:
        suffix = f" matching {topic!r}" if topic else ""
        return f"No {source_key} videos found{suffix}."

    # Persist one content stub per video. Same shape as RSS podcast: no
    # newsletter row, content_origin tags the row's origin.
    for item in listings:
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
                content_origin="youtube_playlist",
            ),
        )

    shown = len(listings)
    if topic:
        header = (
            f"{shown} of {total_matching} {source_key} videos matching " f"{topic!r}:\n"
            if shown < total_matching
            else f"All {shown} {source_key} videos matching {topic!r}:\n"
        )
    else:
        header = (
            f"Latest {shown} {source_key} videos (playlist has {total_unfiltered}):\n"
            if shown < total_unfiltered
            else f"Latest {shown} {source_key} videos (this is all):\n"
        )
    lines = [header]
    for i, item in enumerate(listings, 1):
        content_id = make_subscription_content_id(source_key, item.url)
        entry = f"{i}. {item.title}\n   id: {content_id}"
        if item.snippet:
            entry += f"\n   {item.snippet}"
        lines.append(entry)
    return "\n".join(lines)
