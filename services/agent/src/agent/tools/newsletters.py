# tools/newsletters.py
# Newsletter listing and fetching tools.

import asyncio
import logging

from textwrap import dedent

from knowledge import store
from livekit.agents import RunContext, function_tool

from agent import newsletters
from agent.sub_agent import EXTRACTION_PROMPT, sub_agent_call

from ._common import (
    MAX_CONTENT_CHARS,
    MIN_EXTRACTION_CHARS,
    NewsletterSource,
    build_date_query,
    validate_url,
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

    # TODO: Consider truncating like fetch_listing_article / fetch_user_content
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

    content_id_line = f"[content_id: {content_id}]"

    # Short content: return directly, extraction cost exceeds savings.
    if len(content) < MIN_EXTRACTION_CHARS:
        logger.info(
            "fetch_listing_article: short content (%d chars), skipping extraction",
            len(content),
        )
        return f"{content_id_line}\n\n{wrap_untrusted(content)}"

    # Extract key information via sub-agent — raw content never enters main context.
    # Pass full content if bypass_truncation, otherwise truncated.
    source_content = content if bypass_truncation else content[:MAX_CONTENT_CHARS]
    try:
        extraction = await sub_agent_call(
            content=source_content,
            instruction=EXTRACTION_PROMPT,
        )
        logger.info(
            "fetch_listing_article: extracted %d chars from %d chars",
            len(extraction),
            len(source_content),
        )
        return f"{content_id_line}\n\n<extraction>\n{extraction}\n</extraction>"
    except Exception:
        logger.warning(
            "fetch_listing_article: extraction failed, falling back to raw content",
            exc_info=True,
        )
        # Fallback: return truncated raw content (original behavior)
        truncated = content[:MAX_CONTENT_CHARS]
        return f"{content_id_line}\n\n{wrap_untrusted(truncated)}"
