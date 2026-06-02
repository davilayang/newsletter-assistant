# tools/subscriptions.py
# Subscription tools exposed to the voice agent — two doing tools and one
# metadata helper:
#   list_subscription_sources  — metadata; what sources exist
#   fetch_subscription         — content; "give me the latest from X"
#   fetch_subscription_item    — drilldown; fetch one URL from a listing

import asyncio
import functools
import logging

from knowledge import store
from livekit.agents import RunContext, function_tool

from agent import subscriptions
from agent.subscriptions import make_subscription_content_id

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
    one `"alias" / "alias" → key  [type]` line per source so you can map
    the spoken name to the canonical `source` key needed by
    `fetch_subscription`.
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
      - For content-only emails (The Batch, Boring Cash Cow), returns the
        full email body inline — summarise and discuss directly; no
        follow-up `fetch_subscription_item` call is needed.
      - For podcasts, returns a numbered episode listing.

    For listing-style sources, the user typically picks an item from the
    listing and you then call `fetch_subscription_item(url, source)` to
    get the full content. Don't ask for permission between the listing
    and the item fetch — the user's choice IS the permission.

    Args:
        source: Subscription key. Call list_subscription_sources for options.
        when: "latest" (default), "today", "yesterday", or YYYY-MM-DD.
            Ignored for podcasts (always returns latest episodes).
        topic: Optional case-insensitive substring filter — subject line for
            emails, episode title for podcasts.
    """
    logger.info("fetch_subscription: source=%s when=%s topic=%r", source, when, topic)

    # `source` is Literal-constrained to known subscription keys, so direct
    # lookup is safe (no fuzzy matching needed).
    cfg = subscriptions.SUBSCRIPTIONS[source]

    context.session.generate_reply(
        instructions=f"Tell the user you're fetching from {cfg['label']} now."
    )

    match cfg["type"]:
        case "rss_podcast":
            content = await subscriptions.fetch_rss_subscription(
                source,
                cfg["type_attrs"]["feed_url"],
                topic=topic,
                default_author=cfg.get("default_author", ""),
            )
            return wrap_untrusted(content)

        case "youtube_playlist":
            content = await subscriptions.fetch_youtube_subscription(
                source,
                cfg["type_attrs"]["playlist_id"],
                topic=topic,
                default_author=cfg.get("default_author", ""),
            )
            return wrap_untrusted(content)

        case "kp_queue":
            content = await subscriptions.fetch_kp_queue_subscription(
                source,
                cfg["type_attrs"]["queue_db_path"],
                topic=topic,
                default_author=cfg.get("default_author", ""),
            )
            return wrap_untrusted(content)

        case "email_listing" | "email_content":
            # Email-backed sources: find the matching email, return parsed content.
            content, content_id = await subscriptions.fetch_email_subscription(
                source, cfg, when=when, topic=topic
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

    URL provenance: the `url` arg must come from a prior `fetch_subscription`
    listing — never invent it or accept an arbitrary URL here. For URLs the
    user provides directly (Arxiv, PDFs, YouTube), call `fetch_user_content`.

    Returns a structured extraction with always-present sections (Core idea,
    What's new or non-obvious, Named concepts and entities, Likely follow-up
    questions) and adaptive sections when the source supports them (Mechanism,
    Actionable takeaways, Key claims, Notable quotes, Concrete examples).

    For specifics the extraction doesn't have (exact quotes, named examples,
    gaps, tradeoffs), call `ask_about_content` with the content_id printed in
    the extraction header.

    Args:
        url: Article URL or podcast audio URL from the fetch_subscription
            listing output.
        source: The subscription this URL came from — selects the
            ``content_origin`` from the source's cfg. (Fetch tier dispatch
            is owned by the orchestrator and keyed off the URL itself.)
    """
    logger.info("fetch_subscription_item: url=%s source=%s", url, source)
    validate_url(url)
    loop = asyncio.get_running_loop()

    from knowledge.fetcher import fetch_and_cache, tiers_for_url

    content_id = make_subscription_content_id(source, url)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    cfg = subscriptions.SUBSCRIPTIONS[source]
    if cached and cached.content_md:
        logger.info("fetch_subscription_item: cache hit for %s", content_id)
        await loop.run_in_executor(None, lambda: store.touch_content(cached.content_id))
        content = cached.content_md
    else:
        # FIXME: this is wrong, the tool def should be simple and rsuse the same format
        # kp_queue: try kp's local extraction cache before NA's tiered fetcher.
        # If kp already extracted the item, lift the Topic Card, persist into
        # NA's raw_store, and skip the fetch entirely. Falls through to the
        # standard fetch path when there's no cached extraction.
        kp_cached_md: str | None = None
        if cfg["type"] == "kp_queue":
            queue_db_path = cfg["type_attrs"]["queue_db_path"]
            kp_cached_md = await loop.run_in_executor(
                None,
                lambda: subscriptions.try_load_cached_extraction(url, queue_db_path),
            )
            if kp_cached_md:
                logger.info(
                    "fetch_subscription_item: kp_queue cache hit for %s — "
                    "skipping fetch_and_cache",
                    url,
                )
                await loop.run_in_executor(
                    None,
                    functools.partial(
                        store.upsert_content_result,
                        content_id=content_id,
                        source_key=source,
                        content_md=kp_cached_md,
                        scrape_status="full",
                        fetch_tier="kp_queue_cache",
                        fetch_attempts=1,
                        title=cached.title if cached else "",
                        author=cached.author if cached else "",
                        content_date=cached.content_date if cached else None,
                        newsletter_id=cached.newsletter_id if cached else None,
                        url=url,
                        content_origin="kp_queue",
                    ),
                )
                content = kp_cached_md

        if not kp_cached_md:
            logger.info("fetch_subscription_item: cache miss, fetching %s", url)
            context.session.say("Fetching the content now.")

            # Tier dispatch is owned by the orchestrator and keyed off the URL —
            # medium.com → [jina, rapidapi], arxiv.org → [arxiv, jina], YouTube →
            # [youtube_captions], .mp3 → [groq_whisper], everything else →
            # [jina, tavily]. No per-subscription override.
            tiers = tiers_for_url(url)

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
                        content_origin=cfg["type"],
                    ),
                )
            )

            await context.speech_handle.wait_if_not_interrupted([fetch_task])
            # Speech interruption alone is not a reason to drop a completed fetch —
            # the underlying executor work is shielded and may have already
            # persisted content. Only abandon if the fetch is still running.
            if not fetch_task.done():
                logger.info(
                    "fetch_subscription_item: interrupted before fetch completed"
                )
                fetch_task.cancel()
                return None

            content = fetch_task.result()

    if not content:
        # Tell the user — could be rate-limited, paywalled, or just unreachable.
        # The agent should surface this to the user instead of silently returning.
        logger.warning("fetch_subscription_item: no content for %s", url)
        return (
            f"Could not fetch the item at {url}. It may be rate-limited, "
            "paywalled, or temporarily unavailable. Try again in a minute."
        )

    # kp_queue: flip the Notion `Consumed` checkbox so the next listing
    # surfaces only items the user hasn't drilled into yet. Best-effort —
    # mark_consumed swallows Notion errors so a write failure doesn't break
    # the fetch path.
    if cfg["type"] == "kp_queue":
        queue_db_path = cfg["type_attrs"]["queue_db_path"]

        def _flip_consumed() -> None:
            page_id = subscriptions.lookup_notion_page_id_for_url(url, queue_db_path)
            if page_id:
                subscriptions.mark_consumed(page_id)

        await loop.run_in_executor(None, _flip_consumed)

    return await extract_content(
        content, content_id, caller="fetch_subscription_item", context=context
    )
