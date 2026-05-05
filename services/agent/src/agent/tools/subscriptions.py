# tools/subscriptions.py
# Subscription tools exposed to the voice agent — two doing tools and one
# metadata helper:
#   list_subscription_sources  — metadata; what sources exist
#   fetch_subscription         — content; "give me the latest from X"
#   fetch_subscription_item    — drilldown; fetch one URL from a listing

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
    lines: list[str] = []
    summary: list[str] = []
    for key, cfg in subscriptions.SUBSCRIPTIONS.items():
        aliases_str = " / ".join(f'"{a}"' for a in cfg["speech_aliases"])
        src_type = cfg["type"]
        lines.append(f"{aliases_str} → {key}  [{src_type}]")
        summary.append(f"{key}({src_type})")

    logger.info(
        "list_subscription_sources: %d sources — %s",
        len(summary),
        ", ".join(summary),
    )
    return "\n".join(lines)


@function_tool()
async def fetch_subscription(
    context: RunContext,
    source: SubscriptionSource,
    when: str = "latest",
    topic: str | None = None,
) -> str:
    """Fetch content from a subscription.

      - For email newsletters that contain a list of articles (Medium, TLDR),
        returns a numbered article listing from the matching email.
      - For content-only emails (The Batch), returns the full email body.
      - For podcasts, returns a numbered episode listing.

    User typically picks an item from the listing and you then call
    `fetch_subscription_item(url, source)` to get the full content.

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

    context.session.generate_reply(
        instructions=f"Tell the user you're fetching from {cfg['label']} now."
    )

    match cfg["type"]:
        case "rss_podcast":
            content = await subscriptions.fetch_rss_subscription(
                key, cfg["type_attrs"]["feed_url"], topic=topic
            )
            return wrap_untrusted(content)

        case "youtube_playlist":
            content = await subscriptions.fetch_youtube_subscription(
                key, cfg["type_attrs"]["playlist_id"], topic=topic
            )
            return wrap_untrusted(content)

        case "email_listing" | "email_content":
            # Email-backed sources: find the matching email, return parsed content.
            content, content_id = await subscriptions.fetch_email_subscription(
                key, cfg, when=when, topic=topic
            )
            if content_id:
                # email_content source — emit content_id so the LLM can call
                # ask_about_content for follow-ups on the full body.
                return f"[content_id: {content_id}]\n\n{wrap_untrusted(content)}"
            return wrap_untrusted(content)

        case _:
            # Schema validator guarantees type is one of the above; this is a
            # belt-and-braces guard if a new type lands without dispatch.
            return f"Subscription type {cfg['type']!r} has no fetch dispatch."


@function_tool()
async def fetch_subscription_item(
    context: RunContext,
    url: str,
    source: SubscriptionSource,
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
    logger.info("fetch_subscription_item: url=%s source=%s", url, source)
    validate_url(url)
    loop = asyncio.get_running_loop()

    from knowledge.fetcher import fetch_and_cache

    from agent.subscriptions.from_rss import fetch_episode_and_cache

    content_id = store.make_content_id(source, url)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if cached and cached.content_md:
        logger.info("fetch_subscription_item: cache hit for %s", content_id)
        content = cached.content_md
    else:
        logger.info("fetch_subscription_item: cache miss, fetching %s", url)
        context.session.say("Fetching the content now.")

        resolved = subscriptions.resolve(source)
        # cfg is guaranteed by the validator at load time, so direct access
        # is safe; resolve() only returns None for genuinely unknown sources.
        cfg = resolved[1] if resolved else None
        is_podcast = cfg is not None and cfg["type"] == "rss_podcast"

        # TODO: we already define the fetching tiers,
        # shoiuld use the defined tiers to fetch, not like this
        if is_podcast:
            assert cfg is not None  # narrowing for mypy
            feed_url = cfg["type_attrs"]["feed_url"]
            fetch_tiers = cfg["fetch_tiers"]
            fetch_task = asyncio.ensure_future(
                loop.run_in_executor(
                    None,
                    lambda: fetch_episode_and_cache(
                        url,
                        feed_url=feed_url,
                        fetch_tiers=fetch_tiers,
                        title=cached.title if cached else "",
                        author=cached.author if cached else "",
                        content_date=cached.content_date if cached else None,
                        newsletter_id=cached.newsletter_id if cached else None,
                        source_key=source,
                    ),
                )
            )
        else:
            tiers = cfg["fetch_tiers"] if cfg is not None else None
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
                        tiers=tiers,
                    ),
                )
            )

        await context.speech_handle.wait_if_not_interrupted([fetch_task])
        if context.speech_handle.interrupted:
            logger.info("fetch_subscription_item: interrupted by user")
            fetch_task.cancel()
            return None

        content = fetch_task.result()

    # TODO: Could provide more info if made available
    if not content:
        # Tell the user — could be rate-limited, paywalled, or just unreachable.
        # The agent should surface this to the user instead of silently returning.
        logger.warning("fetch_subscription_item: no content for %s", url)
        return (
            f"Could not fetch the item at {url}. It may be rate-limited, "
            "paywalled, or temporarily unavailable. Try again in a minute."
        )

    return await extract_content(content, content_id, caller="fetch_subscription_item")
