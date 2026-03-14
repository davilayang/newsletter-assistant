# src/agent/tools.py
# Function tool definitions for the NewsletterAssistant agent.

import asyncio
import logging

from datetime import date, datetime, timedelta

import dateparser  # type: ignore[import-untyped]

from core.notes import save_note as _save_note
from knowledge import store, vector_store
from knowledge.fetcher import fetch_and_cache
from knowledge.session_store import add_preference as _add_preference
from livekit.agents import RunContext, ToolError, function_tool

from agent import newsletters

logger = logging.getLogger(__name__)

# Truncate fetched content to this length before passing to the LLM,
# to keep context usage predictable.
_MAX_CONTENT_CHARS = 12_000


def _parse_date_param(value: str) -> date | None:
    """Parse a date string: YYYY/MM/DD, YYYY-MM-DD, or natural language via dateparser."""
    # Try exact formats first (fast path)
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    # Fall back to natural language parsing
    parsed = dateparser.parse(
        value,
        settings={
            "PREFER_DATES_FROM": "past",
            "RETURN_AS_TIMEZONE_AWARE": False,
        },
    )
    if parsed is not None:
        return parsed.date()
    return None


def _build_date_query(date_str: str) -> tuple[str, str | None]:
    """Convert a date param into Gmail query fragment.

    Returns (query_fragment, error_message). If error_message is not None,
    the query_fragment should be ignored.
    """
    lower = date_str.lower().strip()

    # Handle relative period keywords → newer_than
    _RECENCY_MAP = {
        "today": "1d",
        "yesterday": "2d",
        "this week": "7d",
        "last week": "14d",
        "past week": "7d",
        "last 7 days": "7d",
        "past 7 days": "7d",
        "this month": "30d",
        "last month": "60d",
        "past month": "30d",
        "last 30 days": "30d",
        "past 30 days": "30d",
    }

    # Special-case "yesterday" to a single-day lookup
    if lower == "yesterday":
        d = date.today() - timedelta(days=1)
        next_day = d + timedelta(days=1)
        return (
            f"after:{d.strftime('%Y/%m/%d')} before:{next_day.strftime('%Y/%m/%d')}",
            None,
        )

    if lower in _RECENCY_MAP:
        return f"newer_than:{_RECENCY_MAP[lower]}", None

    # Try parsing as a specific date → single-day lookup
    parsed_date = _parse_date_param(date_str)
    if parsed_date is not None:
        next_day = parsed_date + timedelta(days=1)
        return (
            f"after:{parsed_date.strftime('%Y/%m/%d')} before:{next_day.strftime('%Y/%m/%d')}",
            None,
        )
    return (
        "",
        f'Date "{date_str}" not recognised. '
        "Ask the user for a specific date, then call this tool "
        "again with YYYY-MM-DD format.",
    )


@function_tool()
async def list_newsletters(
    context: RunContext,
    newsletter: str = "medium",
    date: str = "today",
    subject: str | None = None,
    unread_only: bool = False,
) -> str:
    """List newsletter emails from Gmail. Returns subject, date, and message ID.

    Args:
        newsletter: "medium" (default), "boring cash cow", or "the batch".
        date: When to look. A date like "2026-03-09", or a phrase like
            "today" (default), "yesterday", "last week", "this month".
        subject: Filter by subject keyword.
        unread_only: Only unread emails. Default False.
    """
    logger.info(
        "list_newsletters: newsletter=%s date=%s subject=%s unread=%s",
        newsletter,
        date,
        subject,
        unread_only,
    )
    result = newsletters.resolve(newsletter)
    if result is None:
        logger.warning("list_newsletters: unknown newsletter %r", newsletter)
        return (
            f'Unknown newsletter "{newsletter}". '
            f"Available options are: {newsletters.NEWSLETTER_NAMES}."
        )
    key, cfg = result

    query = cfg["query"]

    # Build date filter
    date_fragment, err = _build_date_query(date)
    if err:
        return err
    if date_fragment:
        query = f"{query} {date_fragment}"

    if subject:
        query = f"{query} subject:{subject}"
    if unread_only:
        query = f"{query} is:unread"

    emails = await newsletters.list_emails(key, query)

    if not emails:
        logger.info("list_newsletters: no emails found for %s", key)
        return f"No {cfg['label']} emails found in Gmail."

    logger.info("list_newsletters: found %d email(s) for %s", len(emails), key)
    lines = [f"Found {len(emails)} {cfg['label']} email(s):\n"]
    for i, email in enumerate(emails, 1):
        lines.append(
            f"{i}. {email['subject']}\n"
            f"   Date: {email['received_at']}\n"
            f"   ID: {email['message_id']}\n"
            f"   Source: {email['source_key']}"
        )
    return "\n".join(lines)


@function_tool()
async def fetch_newsletter(
    context: RunContext,
    message_id: str,
    source_key: str,
) -> str | None:
    """Fetch and parse a newsletter email. Medium returns article listings
    (titles + URLs); The Batch and others return full parsed content.

    Args:
        message_id: Gmail message ID from list_newsletters.
        source_key: "medium", "the_batch", or "boring_cashcow".
    """
    logger.info("fetch_newsletter: message_id=%s source_key=%s", message_id, source_key)
    # Normalize source_key: spaces to underscores for config lookup
    normalized_key = source_key.replace(" ", "_")
    # But the config uses spaces for some keys
    if (
        normalized_key not in newsletters.NEWSLETTERS
        and source_key not in newsletters.NEWSLETTERS
    ):
        # Try fuzzy resolve
        result = newsletters.resolve(source_key)
        if result:
            source_key = result[0]
    elif source_key not in newsletters.NEWSLETTERS:
        source_key = normalized_key

    context.session.generate_reply(
        instructions="Tell the user you're fetching the newsletter now."
    )

    fetch_task = asyncio.ensure_future(
        newsletters.fetch_email_content(message_id, source_key)
    )

    await context.speech_handle.wait_if_not_interrupted([fetch_task])
    if context.speech_handle.interrupted:
        logger.info("fetch_newsletter: interrupted by user")
        fetch_task.cancel()
        return None

    logger.info("fetch_newsletter: completed for message_id=%s", message_id)
    return fetch_task.result()


@function_tool()
async def save_note(
    context: RunContext,
    content: str,
    article_title: str,
    article_url: str,
    source: str = "Medium",
) -> str:
    """Save a note about an article to today's markdown notes file.

    Args:
        content: Note text.
        article_title: Article title.
        article_url: Article URL.
        source: Newsletter name (e.g. "Medium", "The Batch", "Boring Cash Cow").
    """
    logger.info("save_note: title=%r source=%s", article_title, source)
    try:
        loop = asyncio.get_running_loop()
        path = await loop.run_in_executor(
            None,
            lambda: _save_note(content, article_title, article_url, source),
        )
    except OSError as exc:
        logger.error("save_note: failed — %s", exc)
        raise ToolError(f"Failed to save note: {exc}") from exc
    logger.info("save_note: saved to %s", path)
    return f"Note saved to {path}."


# TODO: using Literal to limit the source_key
@function_tool()
async def read_listing_content(
    context: RunContext, url: str, source_key: str = "medium"
) -> str | None:
    """Fetch full content for a listing-based newsletter article (e.g. Medium).

    Args:
        url: Article URL from the newsletter listing.
        source_key: Newsletter source key (default: "medium").
    """
    logger.info("read_listing_content: url=%s source_key=%s", url, source_key)
    loop = asyncio.get_running_loop()

    content_id = store.make_content_id(source_key, url)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if cached and cached.content_md:
        logger.info("read_listing_content: cache hit for %s", content_id)
        content = cached.content_md
    else:
        logger.info("read_listing_content: cache miss, fetching %s", url)
        # Give the user a progress update while fetching
        context.session.generate_reply(
            instructions="Tell the user you're fetching the article now."
        )

        fetch_task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(
                    url,
                    title=cached.title if cached else "",
                    author=cached.author if cached else "",
                    newsletter_date=cached.content_date if cached else None,
                    newsletter_id=cached.newsletter_id if cached else None,
                    source_key=source_key,
                ),
            )
        )

        await context.speech_handle.wait_if_not_interrupted([fetch_task])
        if context.speech_handle.interrupted:
            logger.info("read_listing_content: interrupted by user")
            fetch_task.cancel()
            return None

        content = fetch_task.result()

    if not content:
        logger.warning("read_listing_content: no content for %s", url)
        raise ToolError(
            f"Could not retrieve content for {url}. "
            "The article may be blocked or the auth state may need refreshing."
        )

    logger.info(
        "read_listing_content: returning %d chars", len(content[:_MAX_CONTENT_CHARS])
    )
    return content[:_MAX_CONTENT_CHARS]


@function_tool()
async def index_content(context: RunContext, content_id: str) -> str:
    """Add a content item to the vector knowledge base.
    ONLY call after the user confirms. Never call without asking first.

    Args:
        content_id: Content identifier.
            Medium articles: "medium::<article_url>".
            Newsletters: "<source_key>::<date>" (e.g. "the_batch::2026-03-09").
    """
    logger.info("index_content: content_id=%s", content_id)
    context.disallow_interruptions()

    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        logger.warning("index_content: not in local store — %s", content_id)
        raise ToolError(f"Content not in local store: {content_id}. Read it first.")
    if cached.vector_status == "indexed":
        logger.info("index_content: already indexed — %s", content_id)
        return f"Already indexed: {cached.title or content_id}"

    context.session.generate_reply(
        instructions="Tell the user you're indexing the article now, it may take a moment."
    )

    meta: dict = {
        "title": cached.title,
        "author": cached.author,
        "content_date": cached.content_date.isoformat() if cached.content_date else "",
    }
    if cached.url:
        meta["url"] = cached.url

    await loop.run_in_executor(
        None,
        lambda: vector_store.upsert_content(
            content_id=content_id,
            content_md=cached.content_md,
            metadata=meta,
        ),
    )
    await loop.run_in_executor(
        None, lambda: store.set_vector_status(content_id, "indexed")
    )
    logger.info("index_content: indexed %s", cached.title or content_id)
    return f"Indexed: {cached.title or content_id}"


# TODO: perhaps separate tool for content and conversations
@function_tool()
async def recall(context: RunContext, query: str) -> str:
    """Search past indexed content and past voice conversations.
    Only finds content explicitly indexed via index_content — not everything
    read this session. For current-session context, use conversation history instead.

    Args:
        query: Natural-language search query.
    """
    logger.info("recall: query=%r", query)
    loop = asyncio.get_running_loop()
    content_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search(query, n_results=5),
    )
    conversation_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_conversations(query, n_results=3),
    )

    all_results = sorted(
        content_results + conversation_results, key=lambda r: r.distance
    )

    if not all_results:
        logger.info("recall: no results for %r", query)
        return "No relevant content or past conversations found."
    logger.info("recall: found %d result(s) for %r", len(all_results), query)

    lines = [f"Found {len(all_results)} relevant passage(s):\n"]
    for i, r in enumerate(all_results, 1):
        if r.source == "conversation":
            lines.append(f"{i}. [Past conversation on {r.title}]")
        else:
            lines.append(
                f"{i}. [{r.title or 'Untitled'}]({r.url})"
                + (f" — {r.author}" if r.author else "")
            )
        lines.append(f"   {r.chunk[:300].strip()}…\n")

    return "\n".join(lines)


@function_tool()
async def set_preference(context: RunContext, instruction: str) -> str:
    """Save a user preference as a standing instruction for future sessions.

    Trigger on: "always", "never", "I prefer", "remember that", "from now on".
    Write a clear, self-contained sentence the assistant can follow later.

    Args:
        instruction: A natural-language instruction (e.g. "Keep summaries to 2-3 sentences",
                     "Tell a joke at the start of each conversation",
                     "Skip sponsor sections in newsletters").
    """
    logger.info("set_preference: %s", instruction)
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        lambda: _add_preference(instruction),
    )
    logger.info("set_preference: saved")
    return f"Preference saved: {instruction}"
