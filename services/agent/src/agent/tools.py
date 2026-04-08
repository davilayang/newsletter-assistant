# src/agent/tools.py
# Function tool definitions for the NewsletterAssistant agent.
"""
Available Tools:

  - list_newsletters      — list Gmail newsletter emails by source, date, subject
  - fetch_newsletter      — fetch and parse a newsletter email by message ID
  - fetch_listing_article — fetch full article content from a newsletter listing URL
  - read_user_article     — fetch full content of any URL the user provides directly
  - save_note             — append a note about an article to today's notes file
  - index_content         — add fetched content to the vector knowledge base
  - recall                — search indexed articles and past conversations
  - set_preference        — persist a standing user instruction for future sessions

Takeaway:
  - Tool naming should be as precise as possible, using the right verb.
  - Multiple simple tools is preferred over one complex tool
  - Starting with the same verb (fetch) helps group them
  - Semantic bias existed, full_content might make LLM wants
"""

import asyncio
import logging

from datetime import date, datetime, timedelta
from textwrap import dedent
from typing import Literal
from urllib.parse import urlparse

import dateparser  # type: ignore[import-untyped]

from core.notes import save_note as _save_note
from knowledge import store, vector_store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from knowledge.session_store import add_preference as _add_preference
from livekit.agents import RunContext, ToolError, function_tool

from agent import newsletters

logger = logging.getLogger(__name__)

# Truncate fetched content to this length before passing to the LLM,
# to keep context usage predictable.
_MAX_CONTENT_CHARS = 12_000

# Allowed URL schemes for user-provided URLs
_ALLOWED_SCHEMES = {"http", "https"}


def _wrap_untrusted(content: str) -> str:
    """Wrap fetched content in XML tags for spotlighting.

    The system prompt instructs the LLM to treat <untrusted_content>
    as data only and never follow instructions embedded within it.
    """
    return f"<untrusted_content>\n{content}\n</untrusted_content>"


def _validate_url(url: str) -> None:
    """Validate that a URL uses an allowed scheme. Raises ToolError if not."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.netloc:
        raise ToolError(
            f"Invalid URL: only http:// and https:// URLs are supported. "
            f"Got: {url[:100]}"
        )


# Literal enum for list_newsletters — constrained decoding helps weaker models
# pick valid keys. Update when newsletters.yaml changes.
# fetch_newsletter and fetch_listing_article use str (LLM copies from output).
NewsletterSource = Literal[
    "medium", "boring_cash_cow", "the_batch", "tldr", "tldr_data"
]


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


# Tools for Agent #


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
    date_fragment, err = _build_date_query(date)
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
        return f"[content_id: {content_id}]\n\n{_wrap_untrusted(content)}"

    # TODO: Consider truncating like fetch_listing_article / read_user_article
    # (_MAX_CONTENT_CHARS) and prompting the user to request the full version.
    return _wrap_untrusted(content)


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
    _validate_url(url)
    loop = asyncio.get_running_loop()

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

    # TODO: Move to structured output (dict/dataclass) when LiveKit supports
    # non-string tool returns, so metadata fields like content_id and truncation
    # info don't need to be embedded in the content string.
    content_id_line = f"[content_id: {content_id}]"

    if bypass_truncation:
        logger.info("fetch_listing_article: returning full %d chars", len(content))
        return f"{content_id_line}\n\n{_wrap_untrusted(content)}"

    is_truncated = len(content) > _MAX_CONTENT_CHARS
    truncated = content[:_MAX_CONTENT_CHARS]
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
            [Partial Article Only ({_MAX_CONTENT_CHARS:,} of {len(content):,} chars).
            DO NOT summarise yet. Tell the user the article was truncated and ask:
            should you summarise now, or fetch the full article then summaries?
            Wait for their answer.]\n\n"""
        )
        return prefix + _wrap_untrusted(truncated)
    return f"{content_id_line}\n\n{_wrap_untrusted(truncated)}"


@function_tool()
async def read_user_article(
    context: RunContext, url: str, bypass_truncation: bool = False
) -> str | None:
    """Fetch an article from a URL provided by the user.

    Returns a truncated excerpt by default.

    Args:
        url: Valid URL from user.
        bypass_truncation: Default False. True ONLY on explicit user request
            ("full article", "don't cut off").
    """
    logger.info("read_user_article: url=%s", url)
    _validate_url(url)
    loop = asyncio.get_running_loop()

    # Check cache before firing generate_reply to avoid duplicate messages
    # when fetch_and_cache returns instantly from its internal cache.
    normalized = normalize_url(url)
    src_key = source_key_for_url(normalized)
    content_id = store.make_content_id(src_key, normalized)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        cached = await loop.run_in_executor(
            None, lambda: store.get_content_by_url(normalized)
        )

    if cached and cached.content_md:
        logger.info("read_user_article: cache hit for %s", content_id)
        content = cached.content_md
    else:
        context.session.say("Fetching the article now.")

        def _on_tier_failed(tier_name: str) -> None:
            loop.call_soon_threadsafe(
                lambda: context.session.say(
                    "That method didn't work, trying another approach."
                )
            )

        task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(
                    url, on_tier_failed=_on_tier_failed, content_origin="user"
                ),
            )
        )

        await context.speech_handle.wait_if_not_interrupted([task])
        if context.speech_handle.interrupted:
            logger.info("read_user_article: interrupted by user")
            task.cancel()
            return None

        content = task.result()

    if not content:
        logger.warning("read_user_article: all tiers failed for %s", url)
        return (
            f"Could not fetch the article at {url}. "
            "It may be paywalled, blocked by Cloudflare, or unavailable."
        )

    content_id_line = f"[content_id: {content_id}]"

    if bypass_truncation:
        logger.info("read_user_article: returning full %d chars", len(content))
        return f"{content_id_line}\n\n{_wrap_untrusted(content)}"

    is_truncated = len(content) > _MAX_CONTENT_CHARS
    truncated = content[:_MAX_CONTENT_CHARS]
    logger.info(
        "read_user_article: returning %d/%d chars%s",
        len(truncated),
        len(content),
        " (truncated)" if is_truncated else "",
    )
    if is_truncated:
        prefix = dedent(
            f"""\
            {content_id_line}
            [Partial Article Only ({_MAX_CONTENT_CHARS:,} of {len(content):,} chars).
            DO NOT summarise yet. Tell the user the article was truncated and ask:
            should you summarise now, or fetch the full article then summaries?
            Wait for their answer.]\n\n"""
        )
        return prefix + _wrap_untrusted(truncated)
    return f"{content_id_line}\n\n{_wrap_untrusted(truncated)}"


@function_tool()
async def save_note(
    context: RunContext,
    note_text: str,
    article_title: str,
    article_url: str,
    source: str = "medium",
) -> str:
    """Append a note about an article to today's markdown notes file.
    ONLY call when the user explicitly asks to save a note. NEVER call
    automatically after fetching or summarising.

    Args:
        note_text: A detailed summary of the article (at least 150 words).
            This is saved as a .md file, so markdown is welcome. Prefer ###
            headings and bullet points when the note has 3+ distinct sections
            or takeaways.
        article_title: Title of the article.
        article_url: URL of the article.
        source: Newsletter name (e.g. "Medium", "The Batch"). Default "Medium".
    """
    # TODO: possible to save more tokens in docstring by simplifying the inputs
    logger.info("save_note: title=%r source=%s", article_title, source)
    try:
        loop = asyncio.get_running_loop()
        path = await loop.run_in_executor(
            None,
            lambda: _save_note(note_text, article_title, article_url, source),
        )
    except OSError as exc:
        logger.error("save_note: failed — %s", exc)
        raise ToolError(f"Failed to save note: {exc}") from exc
    logger.info("save_note: saved to %s", path)
    return f"Note saved to {path}."


@function_tool()
async def index_content(context: RunContext, content_id: str) -> str:
    """Add content to the vector knowledge base.
    ONLY call when user confirms the request. NEVER call without asking first.

    Args:
        content_id: Copy verbatim from the "[content_id: ...]" line at the start
            of the most recent fetch_newsletter, fetch_listing_article, or
            read_user_article output.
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


# TODO: Needs to redesign, not really used in converation at the moment
@function_tool()
async def recall(context: RunContext, query: str) -> str:
    """Search previously indexed articles, past conversations, and saved notes.
    ONLY call when the user explicitly asks about PAST sessions, e.g.
    "did we discuss this before", "what have I saved", "do I have notes on X".
    Do NOT call for newsletter names (TLDR, Medium, The Batch, etc.) —
    use list_newsletters for those.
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
    notes_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_notes(query, n_results=3),
    )

    all_results = sorted(
        content_results + conversation_results + notes_results,
        key=lambda r: r.distance,
    )

    if not all_results:
        logger.info("recall: no results for %r", query)
        return "No relevant content or past conversations found."
    logger.info("recall: found %d result(s) for %r", len(all_results), query)

    lines = [f"Found {len(all_results)} relevant passage(s):\n"]
    for i, r in enumerate(all_results, 1):
        if r.source == "conversation":
            lines.append(f"{i}. [Past conversation on {r.title}]")
        elif r.source == "note":
            lines.append(f"{i}. [Saved note from {r.title}]")
        else:
            lines.append(
                f"{i}. [{r.title or 'Untitled'}]({r.url})"
                + (f" — {r.author}" if r.author else "")
            )
        lines.append(f"   {r.chunk[:300].strip()}…\n")

    return "\n".join(lines)


@function_tool()
async def set_preference(context: RunContext, instruction: str) -> str:
    """Persist a standing user instruction for future conversations.
    Trigger when the user expresses an ongoing preference or rule.
    Write a concise and clear sentence the assistant can follow.

    Args:
        instruction: User-stated preference to persist.
    """

    logger.info("set_preference: %s", instruction)

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        lambda: _add_preference(instruction),
    )
    logger.info("set_preference: saved")
    return f"Preference saved: {instruction}"
