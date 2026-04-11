# tools/newsletters.py
# Newsletter listing and fetching tools.

import asyncio
import logging

from textwrap import dedent

from knowledge import store
from livekit.agents import RunContext, function_tool

from agent import newsletters

from ._common import (
    MAX_CONTENT_CHARS,
    NewsletterSource,
    build_date_query,
    wrap_untrusted,
)

logger = logging.getLogger(__name__)


@function_tool()
async def list_newsletters(
    context: RunContext,
    newsletter: NewsletterSource = "medium",
    date: str = "today",
    subject: str | None = None,
) -> str:
    """List Gmail newsletter emails. Returns subject, date, and message ID.

    Args:
        newsletter: Newsletter source. Default "medium".
        date: Date filter. Default "today". Also accepts "yesterday" or YYYY-MM-DD.
        subject: Optional keyword to filter emails by subject line
    """
    # TODO: Change the default to list all newsletter from today, should make
    # the converation smoother, also update the instruciton workflow
    logger.info(
        "list_newsletters: newsletter=%s date=%s subject=%r",
        newsletter,
        date,
        subject,
    )
    result = newsletters.resolve(newsletter)
    if result is None:
        logger.warning("list_newsletters: unknown newsletter %r", newsletter)
        return (
            f'Unknown newsletter "{newsletter}". '
            f"Available options are: {newsletters.NEWSLETTER_NAMES}."
        )
    key, cfg = result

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
    emails = await newsletters.list_emails(key, query)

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


@function_tool()
async def fetch_newsletter(
    context: RunContext,
    message_id: str,
    source_key: NewsletterSource,
) -> str | None:
    """Fetch and parse a newsletter email. Returns article listings
    (titles + URLs) or full content depending on the newsletter format.

    Args:
        message_id: Gmail message ID from list_newsletters.
        source_key: Copy the Source field from list_newsletters output.
    """
    logger.info("fetch_newsletter: message_id=%s source_key=%s", message_id, source_key)

    context.session.generate_reply(
        instructions="Tell the user you're fetching the newsletter now."
    )

    # NOTE: With "The Batch", will try to fetch from Email's Web URL first with
    # jina.ai. Others, just parse the Email's HTML
    content, newsletter_date = await newsletters.fetch_email_content(
        message_id, source_key
    )

    logger.info("fetch_newsletter: completed for message_id=%s", message_id)

    # For content emails, build content_id from source_key + date
    result = newsletters.resolve(source_key)
    nl_type = result[1].get("type", "content_email") if result else "content_email"
    if nl_type != "listing_based" and newsletter_date:
        content_id = store.make_content_id(source_key, newsletter_date.isoformat())
        return f"[content_id: {content_id}]\n\n{wrap_untrusted(content)}"

    # TODO: Consider truncating like fetch_listing_article / read_user_article
    # (_MAX_CONTENT_CHARS) and prompting the user to request the full version.
    return wrap_untrusted(content)


@function_tool()
async def fetch_listing_article(
    context: RunContext,
    url: str,
    source_key: NewsletterSource = "medium",
    bypass_truncation: bool = False,
) -> str | None:
    """Fetch the text of an article URL from a fetch_newsletter listing.

    Returns a truncated excerpt by default.

    Args:
        url: Article URL from the fetch_newsletter listing output.
        bypass_truncation: Default False. True ONLY on explicit user request
            ("full article", "don't cut off").
    """
    logger.info("fetch_listing_article: url=%s source_key=%s", url, source_key)
    from ._common import validate_url

    validate_url(url)
    loop = asyncio.get_running_loop()

    from knowledge.fetcher import fetch_and_cache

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

    # Write article context for the Research panel.
    # TODO: Remove when Research panel queries raw_store.db directly (Phase 2).
    try:
        from core.claude_cli import write_article_context

        title = cached.title if cached else url
        write_article_context(title or url, url, content)
    except Exception:
        logger.debug(
            "fetch_listing_article: failed to write research context", exc_info=True
        )

    # TODO: Move to structured output (dict/dataclass) when LiveKit supports
    # non-string tool returns, so metadata fields like content_id and truncation
    # info don't need to be embedded in the content string.
    content_id_line = f"[content_id: {content_id}]"

    if bypass_truncation:
        logger.info("fetch_listing_article: returning full %d chars", len(content))
        return f"{content_id_line}\n\n{wrap_untrusted(content)}"

    is_truncated = len(content) > MAX_CONTENT_CHARS
    truncated = content[:MAX_CONTENT_CHARS]
    logger.info(
        "fetch_listing_article: returning %d/%d chars%s",
        len(truncated),
        len(content),
        " (truncated)" if is_truncated else "",
    )
    if is_truncated:
        prefix = dedent(
            f"""\
            {content_id_line}
            [Partial Article Only ({MAX_CONTENT_CHARS:,} of {len(content):,} chars).
            DO NOT summarise yet. Tell the user the article was truncated and ask:
            should you summarise now, or fetch the full article then summaries?
            Wait for their answer.]\n\n"""
        )
        return prefix + wrap_untrusted(truncated)
    return f"{content_id_line}\n\n{wrap_untrusted(truncated)}"
