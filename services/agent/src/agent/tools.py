# src/agent/tools.py
# Function tool definitions for the NewsletterAssistant agent.

import asyncio
import logging

from datetime import date, datetime, timedelta

from core.notes import save_note as _save_note
from knowledge import store, vector_store
from knowledge.fetcher import fetch_and_cache
from knowledge.session_store import set_preference as _set_preference
from livekit.agents import RunContext, ToolError, function_tool

from agent import newsletters

logger = logging.getLogger(__name__)

# Truncate fetched content to this length before passing to the LLM,
# to keep context usage predictable.
_MAX_CONTENT_CHARS = 12_000


def _parse_date_param(value: str) -> date | None:
    """Parse a date string in YYYY/MM/DD or YYYY-MM-DD format."""
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


@function_tool()
async def list_newsletters(
    context: RunContext,
    newsletter: str = "medium",
    recency: str = "1d",
    date_on: str | None = None,
    after: str | None = None,
    before: str | None = None,
    subject: str | None = None,
    unread_only: bool = False,
) -> str:
    """List available newsletter emails from Gmail with their metadata.

    Returns a list of emails with subject, date, and message ID. Use
    fetch_newsletter to retrieve the actual content of a specific email.

    Call this when the user asks what is in their newsletter, wants to review
    today's reading, or asks what arrived. If the user names a specific newsletter
    (e.g. "The Batch", "Boring Cash Cow"), pass that name.

    Args:
        newsletter: Which newsletter to list. One of: "medium" (default),
            "boring cash cow", "the batch".
        recency: Limit results to emails newer than this. Uses Gmail's
            `newer_than:` operator (e.g. "1d", "7d", "2m"). Default is "1d".
            Pass '' to disable recency filtering (useful when using
            date_on/after/before).
        date_on: Show emails from a single day. Format: YYYY/MM/DD or
            YYYY-MM-DD (e.g. "2026/03/09"). When set, recency is ignored.
        after: Only return emails after this date (inclusive). Format:
            YYYY/MM/DD or YYYY-MM-DD. When set, recency is ignored.
        before: Only return emails before this date (exclusive). Format:
            YYYY/MM/DD or YYYY-MM-DD.
        subject: Filter emails by subject line keywords (e.g. "transformers").
        unread_only: If True, only return unread emails. Default is False.
    """
    # TODO: the docstring for this tool can be simplified
    # At basic only need to: find letters on a given date, so other things are
    # just wasting tokens
    logger.info(
        "list_newsletters: newsletter=%s recency=%s date_on=%s after=%s before=%s "
        "subject=%s unread=%s",
        newsletter,
        recency,
        date_on,
        after,
        before,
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

    # date_on takes priority: single-day lookup
    if date_on:
        d = _parse_date_param(date_on)
        if d is None:
            return f'Invalid date format "{date_on}". Use YYYY/MM/DD or YYYY-MM-DD.'
        next_day = d + timedelta(days=1)
        query = f"{query} after:{d.strftime('%Y/%m/%d')} before:{next_day.strftime('%Y/%m/%d')}"
    else:
        if after:
            d = _parse_date_param(after)
            if d is None:
                return f'Invalid date format "{after}". Use YYYY/MM/DD or YYYY-MM-DD.'
            query = f"{query} after:{d.strftime('%Y/%m/%d')}"
        if before:
            d = _parse_date_param(before)
            if d is None:
                return f'Invalid date format "{before}". Use YYYY/MM/DD or YYYY-MM-DD.'
            query = f"{query} before:{d.strftime('%Y/%m/%d')}"
        # Only apply recency when no explicit date params are set
        if recency and not after and not before:
            query = f"{query} newer_than:{recency}"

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
    """Fetch and parse the content of a specific newsletter email.

    For Medium, returns a numbered list of article listings (titles + URLs).
    For The Batch and other newsletters, returns the full parsed content.

    Call this after list_newsletters to retrieve the actual content of an email
    the user wants to read.

    Args:
        message_id: The Gmail message ID from list_newsletters results.
        source_key: The source key (e.g. "medium", "the_batch", "boring_cashcow").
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
    """Save a note about an article to today's local markdown notes file.

    Call this when the user asks to take a note, write something down,
    remember something, or save a thought about an article.

    Args:
        content: The note content to save.
        article_title: Title of the article the note is about.
        article_url: URL of the article the note is about.
        source: Newsletter source name (e.g. "Medium", "The Batch", "Boring Cash Cow").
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


@function_tool()
async def read_listing_content(
    context: RunContext, url: str, source_key: str = "medium"
) -> str | None:
    """Fetch and return the full content of an item from a listing-based newsletter.

    Use this after fetch_newsletter returns a listing of articles. Do NOT use
    for content newsletters (The Batch, Boring Cash Cow) — those are already
    fully available from fetch_newsletter.

    Checks the local knowledge base first; if not found, fetches live from
    the web.

    Args:
        url: The article URL, exactly as shown in the newsletter listing.
        source_key: The source key of the listing-based newsletter (default: "medium").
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
    """Add a content item to the searchable knowledge base (vector store).

    Works for any content type — Medium articles, The Batch, Boring Cash Cow, etc.
    For Medium articles, pass the content_id as "medium::<url>".
    For newsletters, pass the content_id as "<source_key>::<date>" (e.g.
    "the_batch::2026-03-09").

    Call this ONLY after the user explicitly confirms they want to save it
    when you asked them. Never call without asking first.

    Args:
        content_id: The content identifier. For Medium articles this is
            "medium::<article_url>". For newsletters like The Batch, this is
            "<source_key>::<newsletter_date>".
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
    """Search past indexed content AND past voice conversations.

    IMPORTANT: This only searches content that has been explicitly indexed
    (via index_content). Content that was merely read or fetched but not
    indexed will NOT appear in results. If the user asks about
    something discussed earlier in this session, use your conversation context
    instead.

    Call this when the user asks what they have read about a topic, wants
    to recall a past article, asks about a previous conversation, or asks a
    question that might be answered by previously indexed content or discussion.

    Args:
        query: A natural-language description of what to search for.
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
async def set_preference(context: RunContext, key: str, value: str) -> str:
    """Save a user preference that persists across sessions.

    Call this when the user says things like "always...", "never...",
    "I prefer...", or "remember that I like...".

    Args:
        key: Short label for the preference (e.g. "summary_style", "skip_sponsors").
        value: The preference value (e.g. "bullet points", "true").
    """
    logger.info("set_preference: %s=%s", key, value)
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        lambda: _set_preference(key, value),
    )
    logger.info("set_preference: saved %s", key)
    return f"Preference saved: {key} = {value}"
