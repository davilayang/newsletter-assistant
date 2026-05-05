# tools/subscriptions.py
# Subscription listing and fetching tools (Gmail newsletters + podcast feeds).

import asyncio
import logging

from textwrap import dedent

from knowledge import store
from livekit.agents import RunContext, function_tool

from agent import subscriptions

from ._common import (
    NewsletterSource,
    build_date_query,
    extract_content,
    validate_url,
    wrap_untrusted,
)

logger = logging.getLogger(__name__)

# need function to hanle
# Email-based subscriuptison: Get email, list all recent emails
# Podcast-based subsrtipsion: Get podcast feed, list all recent reeds (youtbue feed?)


# TODO: rename to `list_subscriptions` (and `subscription:` arg) when the
# prompt-rewrite cleanup PR lands — these are LLM-facing identifiers, so they
# need to be updated alongside main_agent.j2 and the eval scenarios.
@function_tool()
async def list_newsletters(
    context: RunContext,
    newsletter: NewsletterSource = "medium",
    date: str = "today",
    subject: str | None = None,
) -> str:
    """List newsletter emails or podcast episodes. Returns subject, date, and message ID.

    Args:
        newsletter: Newsletter source. Default "medium".
        date: Date filter. Default "today". Also accepts "yesterday" or YYYY-MM-DD.
            Ignored for rss_podcast sources (all recent episodes are listed).
        subject: Optional keyword to filter emails by subject line.
            Ignored for rss_podcast sources.
    """
    # TODO: Change the default to list all newsletter from today, should make
    # the converation smoother, also update the instruciton workflow
    logger.info(
        "list_newsletters: newsletter=%s date=%s subject=%r",
        newsletter,
        date,
        subject,
    )
    result = subscriptions.resolve(newsletter)
    if result is None:
        logger.warning("list_newsletters: unknown newsletter %r", newsletter)
        return (
            f'Unknown newsletter "{newsletter}". '
            f"Available options are: {subscriptions.SUBSCRIPTION_NAMES}."
        )
    key, cfg = result

    # TODO: collapse list_newsletters + fetch_newsletter into a single
    # `fetch_subscription` tool and push the per-type branching into modular
    # helpers (from_email.py / from_rss.py / future from_youtube.py).
    # See ai-plannings/2026-05-04_subscription-fetch-redesign.md.
    # Dispatch on source type.
    if cfg.get("type") == "rss_podcast":
        issues = await subscriptions.list_podcast_episodes(key, cfg["feed_url"])
        if not issues:
            logger.info("list_newsletters: no episodes found for %s", key)
            return f"No {cfg['label']} episodes found in feed."
        logger.info("list_newsletters: found %d issue(s) for %s", len(issues), key)
        lines = [f"Found {len(issues)} {cfg['label']} issue(s):\n"]
        for i, issue in enumerate(issues, 1):
            lines.append(
                dedent(
                    f"""\
                {i}. {issue['subject']}
                   Date: {issue['date']}
                   ID: {issue['message_id']}
                   Source: {issue['source_key']}"""
                )
            )
        return "\n".join(lines)

    query = cfg["query"]  # Email Query

    # Build date filter
    date_fragment, err = build_date_query(date)
    if err:
        return err
    if date_fragment:
        query = f"{query} {date_fragment}"

    _NULL_SENTINELS = {"none", "null", "n/a", "no filter", ""}
    if subject and subject.lower().strip() not in _NULL_SENTINELS:
        query = f"{query} subject:{subject}"
    emails = await subscriptions.list_emails(key, query)

    if not emails:
        logger.info("list_newsletters: no emails found for %s", key)
        return f"No {cfg['label']} emails found in Gmail."

    logger.info("list_newsletters: found %d email(s) for %s", len(emails), key)
    lines = [f"Found {len(emails)} {cfg['label']} email(s):\n"]
    for i, email in enumerate(emails, 1):
        lines.append(
            dedent(
                f"""\
            {i}. {email['subject']}
               Date: {email['received_at']}
               ID: {email['message_id']}
               Source: {email['source_key']}"""
            )
        )
    return "\n".join(lines)


# TODO: rename to `fetch_subscription` when the prompt-rewrite cleanup PR lands
# (LLM-facing — coupled with main_agent.j2 + eval scenarios).
@function_tool()
async def fetch_newsletter(
    context: RunContext,
    message_id: str,
    source_key: NewsletterSource,
) -> str | None:
    """Fetch and parse a newsletter email or podcast feed issue. Returns article
    listings (titles + URLs) or full content depending on the newsletter format.

    Args:
        message_id: Gmail message ID (for email sources) or podcast issue ID
            of the form "{source_key}::{YYYY-MM-DD}" (for rss_podcast sources).
            Copy the ID field from list_newsletters output.
        source_key: Copy the Source field from list_newsletters output.
    """
    logger.info("fetch_newsletter: message_id=%s source_key=%s", message_id, source_key)

    context.session.generate_reply(
        instructions="Tell the user you're fetching the newsletter now."
    )

    # TODO: collapse into single `fetch_subscription` tool with modular
    # per-source helpers — see ai-plannings/2026-05-04_subscription-fetch-redesign.md.
    # Dispatch on source type.
    resolved = subscriptions.resolve(source_key)
    nl_type = resolved[1].get("type", "content_email") if resolved else "content_email"

    if nl_type == "rss_podcast":
        cfg = resolved[1]  # type: ignore[index]
        content, newsletter_date = await subscriptions.fetch_podcast_issue(
            message_id, source_key, cfg["feed_url"]
        )
        logger.info(
            "fetch_newsletter: podcast issue fetched for message_id=%s", message_id
        )
        return wrap_untrusted(content)

    # NOTE: With "The Batch", will try to fetch from Email's Web URL first with
    # jina.ai. Others, just parse the Email's HTML
    content, newsletter_date = await subscriptions.fetch_email_content(
        message_id, source_key
    )

    logger.info("fetch_newsletter: completed for message_id=%s", message_id)

    # For content emails, build content_id from source_key + date
    if nl_type != "listing_based" and newsletter_date:
        content_id = store.make_content_id(source_key, newsletter_date.isoformat())
        return f"[content_id: {content_id}]\n\n{wrap_untrusted(content)}"

    # TODO: Consider truncating like fetch_listing_article / fetch_user_content
    # (_MAX_CONTENT_CHARS) and prompting the user to request the full version.
    return wrap_untrusted(content)


@function_tool()
async def fetch_listing_article(
    context: RunContext,
    url: str,
    source_key: NewsletterSource = "medium",
) -> str | None:
    """Fetch the text of an article or podcast episode URL from a fetch_newsletter listing.

    Returns a structured extraction of key points.
    For detailed follow-up questions, use ask_about_content with the content_id.

    Args:
        url: Article or audio URL from the fetch_newsletter listing output.
    """
    logger.info("fetch_listing_article: url=%s source_key=%s", url, source_key)
    validate_url(url)
    loop = asyncio.get_running_loop()

    from knowledge.fetcher import fetch_and_cache
    from knowledge.fetcher.orchestrator import fetch_episode_and_cache

    content_id = store.make_content_id(source_key, url)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if cached and cached.content_md:
        logger.info("fetch_listing_article: cache hit for %s", content_id)
        content = cached.content_md
    else:
        logger.info("fetch_listing_article: cache miss, fetching %s", url)
        context.session.say("Fetching the article now.")

        # For podcast RSS sources, prefer YouTube captions before Whisper.
        # The YT URL (if any) is re-derived from the feed at fetch time —
        # we only need feed_url, no per-row secondary_url lookup.
        resolved = subscriptions.resolve(source_key)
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
                        source_key=source_key,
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
                        source_key=source_key,
                    ),
                )
            )

        await context.speech_handle.wait_if_not_interrupted([fetch_task])
        if context.speech_handle.interrupted:
            logger.info("fetch_listing_article: interrupted by user")
            fetch_task.cancel()
            return None

        content = fetch_task.result()

    if not content:
        logger.warning("fetch_listing_article: no content for %s", url)
        return (
            f"Could not fetch the article at {url}. "
            "It may be paywalled, blocked, or unavailable."
        )

    return await extract_content(content, content_id, caller="fetch_listing_article")
