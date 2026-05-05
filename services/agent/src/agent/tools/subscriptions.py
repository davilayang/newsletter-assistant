# tools/subscriptions.py
# Subscription tools exposed to the voice agent.
#
# Three tools, narrowly scoped:
#   list_subscription_sources  — metadata; what sources exist
#   fetch_subscription         — content; "give me the latest from X"
#   fetch_item                 — drilldown; fetch one URL from a listing

import asyncio
import logging

from knowledge import store
from livekit.agents import RunContext, function_tool

from agent import subscriptions

from ._common import (
    SubscriptionSource,
    extract_content,
    validate_url,
    wrap_untrusted,
)

logger = logging.getLogger(__name__)


@function_tool()
async def list_subscription_sources(context: RunContext) -> str:
    """List all configured subscription sources with their speech aliases.
    Call this when the user names a source you don't recognise — it returns
    enough info to map a spoken name to a canonical source key.
    """
    logger.info("list_subscription_sources")
    lines: list[str] = []
    for key, cfg in subscriptions.SUBSCRIPTIONS.items():
        aliases = cfg.get("speech_aliases", [cfg.get("label", key)])
        aliases_str = " / ".join(f'"{a}"' for a in aliases)
        src_type = cfg.get("type", "content_email")
        lines.append(f"{aliases_str} → {key}  [{src_type}]")
    return "\n".join(lines)


@function_tool()
async def fetch_subscription(
    context: RunContext,
    source: SubscriptionSource,
    when: str = "latest",
    topic: str | None = None,
) -> str:
    """Fetch content from a subscription. For email newsletters that contain
    a list of articles (Medium, TLDR), returns a numbered article listing
    from the matching email. For content-only emails (The Batch), returns
    the full email body. For podcasts, returns a numbered episode listing.

    The user typically picks an item from the listing and you then call
    `fetch_item(url, source)` to get the full content.

    Args:
        source: Subscription key. Call list_subscription_sources for options.
        when: "latest" (default), "today", "yesterday", or YYYY-MM-DD.
            Ignored for podcasts (always returns latest episodes).
        topic: Optional case-insensitive substring filter — subject line for
            emails, episode title for podcasts.
    """
    logger.info("fetch_subscription: source=%s when=%s topic=%r", source, when, topic)
    resolved = subscriptions.resolve(source)
    if resolved is None:
        logger.warning("fetch_subscription: unknown source %r", source)
        return (
            f'Unknown source "{source}". '
            "Call list_subscription_sources to see what's available."
        )
    key, cfg = resolved
    src_type = cfg.get("type", "content_email")

    context.session.generate_reply(
        instructions=f"Tell the user you're fetching from {cfg.get('label', key)} now."
    )

    if src_type == "rss_podcast":
        content = await subscriptions.fetch_rss_subscription(
            key, cfg["feed_url"], topic=topic
        )
        return wrap_untrusted(content)

    # Email-backed sources: find the matching email, return its parsed content.
    content = await subscriptions.fetch_email_subscription(
        key, cfg, when=when, topic=topic
    )

    # For content_email sources, attach a content_id so the LLM can ask
    # follow-up questions via ask_about_content.
    if src_type == "content_email":
        # We can't know the exact content_id without re-fetching; the helper
        # returns content only. Future work: have the helper return (content,
        # content_id). For now, content_id is recoverable by source + date.
        return wrap_untrusted(content)

    return wrap_untrusted(content)


@function_tool()
async def fetch_item(
    context: RunContext,
    url: str,
    source: SubscriptionSource = "medium",
) -> str | None:
    """Fetch the full text of an item URL from a fetch_subscription listing.
    Returns a structured key-points extraction.

    For detailed follow-up questions, use `ask_about_content` with the
    content_id printed alongside the extraction.

    Args:
        url: Article URL or podcast audio URL from the fetch_subscription
            listing output.
        source: The subscription this URL came from (matters for podcast
            sources so the YT URL can be re-derived from the feed).
    """
    logger.info("fetch_item: url=%s source=%s", url, source)
    validate_url(url)
    loop = asyncio.get_running_loop()

    from knowledge.fetcher import fetch_and_cache
    from knowledge.fetcher.orchestrator import fetch_episode_and_cache

    content_id = store.make_content_id(source, url)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if cached and cached.content_md:
        logger.info("fetch_item: cache hit for %s", content_id)
        content = cached.content_md
    else:
        logger.info("fetch_item: cache miss, fetching %s", url)
        context.session.say("Fetching the item now.")

        resolved = subscriptions.resolve(source)
        is_podcast = resolved is not None and resolved[1].get("type") == "rss_podcast"

        if is_podcast:
            feed_url = resolved[1]["feed_url"]  # type: ignore[index]
            fetch_task = asyncio.ensure_future(
                loop.run_in_executor(
                    None,
                    lambda: fetch_episode_and_cache(
                        url,
                        feed_url=feed_url,
                        title=cached.title if cached else "",
                        author=cached.author if cached else "",
                        content_date=cached.content_date if cached else None,
                        newsletter_id=cached.newsletter_id if cached else None,
                        source_key=source,
                    ),
                )
            )
        else:
            fetch_task = asyncio.ensure_future(
                loop.run_in_executor(
                    None,
                    lambda: fetch_and_cache(
                        url,
                        title=cached.title if cached else "",
                        author=cached.author if cached else "",
                        content_date=cached.content_date if cached else None,
                        newsletter_id=cached.newsletter_id if cached else None,
                        source_key=source,
                    ),
                )
            )

        await context.speech_handle.wait_if_not_interrupted([fetch_task])
        if context.speech_handle.interrupted:
            logger.info("fetch_item: interrupted by user")
            fetch_task.cancel()
            return None

        content = fetch_task.result()

    if not content:
        # Tell the user — could be rate-limited, paywalled, or just unreachable.
        # The agent should surface this to the user instead of silently returning.
        logger.warning("fetch_item: no content for %s", url)
        return (
            f"Could not fetch the item at {url}. It may be rate-limited, "
            "paywalled, or temporarily unavailable. Try again in a minute."
        )

    return await extract_content(content, content_id, caller="fetch_item")
