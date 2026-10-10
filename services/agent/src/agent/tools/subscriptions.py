# tools/subscriptions.py
# Subscription tools exposed to the voice agent — two doing tools and one
# metadata helper:
#   list_subscription_sources  — metadata; what sources exist
#   fetch_subscription         — content; "give me the latest from X"
#   fetch_subscription_item    — drilldown; fetch one URL from a listing

import asyncio
import logging

from typing import Annotated

from annotated_types import Ge
from knowledge import store
from knowledge.fetcher.extract_client import content_type_for_source
from knowledge.fetcher.orchestrator import source_key_for_url
from livekit.agents import RunContext, function_tool

from agent import subscriptions
from agent.subscriptions._handlers import get_handler

from ._common import (
    SubscriptionSource,
    extract_content,
    open_precomputed_extraction,
    persist_topic_card,
    spawn_publish_followups,
    wrap_untrusted,
)

logger = logging.getLogger(__name__)

# Grace period before the "Fetching the content now." filler fires. Cache-tier
# HITs (kp_queue_cache, corpus) return in <100ms; slow tiers take seconds.
# Skipping the filler on fast fetches avoids a useless utterance and removes
# a competing SpeechHandle from the post-tool scheduling window.
_FILLER_GRACE_S = 0.4


@function_tool()
async def list_subscription_sources(context: RunContext) -> str:
    """List all available subscription with alias and key for 'fetch_subscription'

    Return as `"alias" / "alias" → key  [type]` line per source, and the aliases
    cover the spoken forms — nicknames, expansions, and the shapes speech-to-text
    tends to produce — that the bare keys do not.

    Call it when what you heard is a source name but cannot map to known keys,
    or when `fetch_subscription` does not recognise the source key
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
    page: Annotated[int, Ge(1)] = 1,
) -> str:
    """Fetch content from a subscription.

      - Most sources return a numbered listing to pick from — a saved-link
        queue, an article digest (Medium, TLDR), or a video playlist.
      - A few return one whole issue inline (The Batch) — summarise and
        discuss it directly; no follow-up `fetch_subscription_item` call
        is needed, and drill-downs go to `ask_about_content`.

    For listing-style sources, each item carries an `id: <content_id>`
    line — pick the user's choice and call `fetch_subscription_item(content_id)`
    with that id. Don't ask for permission between the listing and the
    item fetch — the user's choice IS the permission.

    Args:
        source: Subscription key. Call list_subscription_sources for options.
        when: "latest" (default), "today", "yesterday", or YYYY-MM-DD.
            Ignored for podcasts (always returns latest episodes).
        topic: Optional case-insensitive substring filter — subject line for
            emails, episode title for podcasts.
        page: 1-indexed page number for sources that paginate (rss_podcast,
            youtube_playlist, kp_queue). When a listing's header says
            "more available", call this tool again with `page` set to one
            higher than the `page` you used on the previous call (or
            `page=2` if you didn't pass `page` before). Pagination is the
            right knob for "more" / "older"; don't re-run with a different
            `when` or `topic` as a substitute. Has no effect on email
            sources; use `when=` for an older issue.
    """
    logger.info(
        "fetch_subscription: source=%s when=%s topic=%r page=%d",
        source,
        when,
        topic,
        page,
    )

    # `source` is Literal-constrained to known subscription keys, so direct
    # lookup is safe (no fuzzy matching needed).
    cfg = subscriptions.SUBSCRIPTIONS[source]

    context.session.say(f"Fetching from {cfg['label']} now.")

    match cfg["type"]:
        case "rss_podcast":
            content = await subscriptions.fetch_rss_subscription(
                source,
                cfg["type_attrs"]["feed_url"],
                topic=topic,
                default_author=cfg.get("default_author", ""),
                page=page,
            )
            return wrap_untrusted(content)

        case "youtube_playlist":
            content = await subscriptions.fetch_youtube_subscription(
                source,
                cfg["type_attrs"]["playlist_id"],
                topic=topic,
                default_author=cfg.get("default_author", ""),
                page=page,
            )
            return wrap_untrusted(content)

        case "kp_queue":
            content = await subscriptions.fetch_kp_queue_subscription(
                source,
                topic=topic,
                default_author=cfg.get("default_author", ""),
                page=page,
            )
            return wrap_untrusted(content)

        case "email_listing" | "email_content":
            # Email-backed sources: find the matching email, return parsed content.
            content, content_id = await subscriptions.fetch_email_subscription(
                source, cfg, when=when, topic=topic, page=page
            )
            if content_id:
                # email_content source — emit content_id so the LLM can call
                # ask_about_content for follow-ups on the full body.
                #
                # KNOWN GAP, deliberately not fixed. This is the only place an
                # email_content issue can be opened — the whole issue arrives
                # here, no drilldown call — and it stamps the header by hand
                # instead of going through `open_precomputed_extraction`. The
                # model can read the id back, so ask_about_content works, but
                # `set_active_content_id` is never called: `start_apply_coaching`
                # refuses with "no content is open yet" and the resume offer is
                # skipped — the same defect that helper was written to close on
                # the precomputed path. `fetch_subscription` is also absent
                # from session_store's `_FETCH_TOOLS`, so the session-start
                # resume resolver never targets an issue opened here and the
                # prior-discussion lookup does not treat it as a new piece.
                #
                # Left as-is: `the_batch` and `boring_cash_cow` are the only
                # email_content sources and both are on a deprecating path. If
                # either survives, or a new email_content source is added,
                # return `open_precomputed_extraction(content_id, ...)` here —
                # it already performs all three side effects.
                return f"[content_id: {content_id}]\n\n{wrap_untrusted(content)}"
            return wrap_untrusted(content)

        case _:
            # Schema validator guarantees type is one of the above; this is a
            # belt-and-braces guard if a new type lands without dispatch.
            return f"Subscription type {cfg['type']!r} has no fetch dispatch."


@function_tool()
async def fetch_subscription_item(
    context: RunContext,
    content_id: str,
) -> str | None:
    """Fetch the full text of an item from a fetch_subscription listing.

    Pass the `content_id` printed in the listing — never invent it, and never
    pass a URL here. For URLs the user supplies directly (arbitrary article,
    PDF, YouTube link), call `fetch_user_content` instead.

    Returns a structured extraction. Which sections it carries depends on which
    extractor produced it, so read the headers you are given rather than
    assuming a section is there. A header carrying a parenthesised number states
    how many entries follow it, and the entries under it are numbered.

    For specifics the extraction doesn't have (exact quotes, named examples,
    gaps, tradeoffs), call `ask_about_content` with the same content_id.

    Args:
        content_id: The id printed in the listing — the source and URL are
            resolved from the cached stub written when the listing rendered.
    """
    logger.info("fetch_subscription_item: content_id=%s", content_id)
    loop = asyncio.get_running_loop()

    from knowledge.fetcher import fetch_and_cache, tiers_for_url

    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if cached is None or not cached.url or not cached.source_key:
        logger.warning("fetch_subscription_item: no stub for %s", content_id)
        return (
            f"Couldn't resolve {content_id}. Re-run `fetch_subscription` to "
            "refresh the listing — the id may be stale."
        )

    url = cached.url
    source = cached.source_key
    cfg = subscriptions.SUBSCRIPTIONS.get(source)
    if cfg is None:
        logger.warning(
            "fetch_subscription_item: stub references missing source %r", source
        )
        return (
            f"Couldn't resolve {content_id} — the source ({source}) is no "
            "longer configured. Run `fetch_subscription` for an active source."
        )
    handler = get_handler(cfg["type"])
    if cached.content_md:
        logger.info("fetch_subscription_item: cache hit for %s", content_id)
        await loop.run_in_executor(None, lambda: store.touch_content(cached.content_id))
        content = cached.content_md
    else:
        logger.info("fetch_subscription_item: cache miss, fetching %s", url)

        # Tier chain = per-source prefix (noop for most) + URL-kind default.
        tiers: list[str] = [*handler.prefix_tiers(url), *tiers_for_url(url)]

        fetch_task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(
                    url,
                    title=cached.title or "",
                    author=cached.author or "",
                    content_date=cached.content_date,
                    newsletter_id=cached.newsletter_id,
                    source_key=source,
                    tiers=tiers,
                    content_origin=cfg["type"],
                    content_id=cached.content_id,
                ),
            )
        )

        # Race the fetch against a short grace window. Sub-second tiers
        # (kp_queue_cache HIT, corpus HIT via a peer tier) return before
        # the user could notice silence — emitting "Fetching the content
        # now." in that window queues a useless SpeechHandle that competes
        # with the post-tool content-delivery reply (Notion bug
        # 380d130d…11b: consecutive cache-HIT drilldowns stalled when the
        # filler raced the next reply through the scheduler).
        try:
            await asyncio.wait_for(asyncio.shield(fetch_task), timeout=_FILLER_GRACE_S)
        except asyncio.TimeoutError:
            context.session.say("Fetching the content now.")

        await context.speech_handle.wait_if_not_interrupted([fetch_task])
        # Speech interruption alone is not a reason to drop a completed fetch —
        # the underlying executor work is shielded and may have already
        # persisted content. Only abandon if the fetch is still running.
        if not fetch_task.done():
            logger.info("fetch_subscription_item: interrupted before fetch completed")
            fetch_task.cancel()
            return None

        content = fetch_task.result()

    if not content:
        # Tell the user — could be rate-limited, paywalled, or just unreachable.
        # The agent should surface this to the user instead of silently returning.
        logger.warning("fetch_subscription_item: no content for %s", content_id)
        return (
            f"Could not fetch {content_id}. It may be rate-limited, "
            "paywalled, or temporarily unavailable. Try again in a minute."
        )

    # post_fetch fires on every successful drilldown (cache hit or fresh
    # fetch) — drilling in is the consume signal regardless of layer.
    await loop.run_in_executor(None, lambda: handler.post_fetch(content_id, url))

    # extract_override returns precomputed extraction artifacts (e.g.
    # kp_queue surfaces kp's three-call outputs) so NA can skip its sub-agent
    # extract. content_md (the raw body) stays persisted for
    # ask_about_content; kp's narrative becomes the tool result (the spoken
    # intro), the TopicCard is mirrored into NA's corpus so the next turn's
    # Topic Card injection fires, and the Followups questions publish as
    # chips — same downstream wiring as the sub-agent extraction path.
    override = await loop.run_in_executor(
        None, lambda: handler.extract_override(content_id, url, content)
    )
    if override is not None:
        if override.topic_card is not None:
            await loop.run_in_executor(
                None,
                persist_topic_card,
                content_id,
                override.topic_card,
                override.topic_card_label,
            )
        if override.followups is not None:
            spawn_publish_followups(context, content_id, override.followups.questions)
        # Speak kp's narrative (the rich intro — numbers, quotes, entities),
        # matching what NA's own sources deliver. When kp wrote no narrative
        # the override is None (handled above) and this path is never reached.
        # Routed through open_precomputed_extraction so skipping OUR extract
        # doesn't also skip the header and the session's active content_id.
        return open_precomputed_extraction(content_id, override.narrative_md)

    return await extract_content(
        content,
        content_id,
        caller="fetch_subscription_item",
        content_type=content_type_for_source(source_key_for_url(url)),
        context=context,
    )
