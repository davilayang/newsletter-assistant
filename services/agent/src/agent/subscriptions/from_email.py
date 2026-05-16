# agent/subscriptions/from_email.py
# Gmail-backed subscription sources: listing-based (Medium, TLDR) and content
# emails (The Batch, BoringCashCow). Pulls messages via the Gmail API, parses
# HTML with the per-source parser, and persists rows to the shared store.

import asyncio
import functools

from datetime import date, datetime, timedelta

from core.gmail import ops as gmail_ops
from knowledge import store
from knowledge.fetcher.jina import fetch as jina_fetch
from knowledge.parsers.medium import parse_medium_newsletter
from knowledge.parsers.the_batch import extract_web_view_url, parse_the_batch_html
from knowledge.parsers.tldr import parse_tldr_newsletter, resolve_shortlinks
from livekit.agents import ToolError

from agent.subscriptions.registry import SUBSCRIPTIONS


def _parse_email_date(received_at: str) -> date | None:
    if not received_at:
        return None
    try:
        return datetime.strptime(received_at, "%a %d %b %Y %H:%M UTC").date()
    except ValueError:
        return None


_DATE_KEYWORDS = {"latest", "today", "yesterday"}

# Gmail search operator characters that an LLM-controlled `topic` must not
# smuggle through. Stripping these prevents a phishing email from being
# surfaced via something like `topic = '" OR from:attacker'`.
_TOPIC_BLOCKED = '"():'


def _sanitise_topic(topic: str) -> str | None:
    """Strip Gmail operator characters from a topic and quote-wrap the rest.
    Returns None if nothing meaningful is left."""
    cleaned = "".join(c for c in topic if c not in _TOPIC_BLOCKED).strip()
    if not cleaned:
        return None
    return f'subject:"{cleaned}"'


def _build_query(base_query: str, when: str, topic: str | None) -> str:
    """Augment the Gmail base query with an optional date filter and subject filter.

    when:
        "latest"     → no date filter (Gmail returns newest matching first)
        "today"      → newer_than:1d
        "yesterday"  → newer_than:2d AND older_than:1d
        YYYY-MM-DD   → after:<date> AND before:<date+1>

    Raises ValueError on a malformed YYYY-MM-DD `when` so the caller can
    surface the typo to the LLM instead of silently dropping the filter.
    """
    parts = [base_query]
    when_lower = when.lower().strip()
    if when_lower in _DATE_KEYWORDS:
        if when_lower == "today":
            parts.append("newer_than:1d")
        elif when_lower == "yesterday":
            parts.append("newer_than:2d older_than:1d")
        # "latest" → no extra filter
    else:
        # Strict parse — reject bad date strings rather than silently dropping
        # the filter (which would conflate "2026-13-01" with "latest").
        d = datetime.strptime(when, "%Y-%m-%d").date()
        next_day = d + timedelta(days=1)
        parts.append(f"after:{d.isoformat()} before:{next_day.isoformat()}")
    if topic:
        clause = _sanitise_topic(topic)
        if clause:
            parts.append(clause)
    return " ".join(parts)


async def fetch_email_subscription(
    source_key: str,
    cfg: dict,
    *,
    when: str = "latest",
    topic: str | None = None,
) -> tuple[str, str | None]:
    """Find the most recent email matching ``when``/``topic`` and return its
    parsed content. For email_listing sources returns a numbered article
    listing; for email_content sources returns the full email body.

    Returns ``(content, content_id)`` — content_id is set only for
    email_content sources where the LLM may want to call ``ask_about_content``;
    email_listing sources return ``None`` because the body is just a list of
    items the LLM must drill into via ``fetch_subscription_item``.

    The first element is a user-facing message ("No <label> email found …")
    if nothing matched.
    """
    loop = asyncio.get_event_loop()
    try:
        query = _build_query(cfg["type_attrs"]["query"], when, topic)
    except ValueError:
        return (
            f"Date {when!r} not recognised. Use 'latest', 'today', 'yesterday', "
            f"or YYYY-MM-DD.",
            None,
        )

    emails = await loop.run_in_executor(
        None,
        lambda: gmail_ops.list_messages(max_results=1, query=query),
    )
    if not emails:
        return f"No {cfg.get('label', source_key)} email found for that query.", None

    message_id = emails[0]["id"]
    content, newsletter_date = await fetch_email_content(message_id, source_key)

    content_id: str | None = None
    if cfg["type"] == "email_content" and newsletter_date is not None:
        from knowledge.store import make_content_id

        content_id = make_content_id(source_key, newsletter_date.isoformat())
    return content, content_id


async def fetch_email_content(
    message_id: str, source_key: str
) -> tuple[str, date | None]:
    """Fetch, parse, store, and return the content of a single newsletter email.

    For listing-based newsletters (Medium): parses listings, creates content stubs,
    returns a numbered list.
    For content newsletters (The Batch, etc.): parses to markdown, stores in both
    newsletters and contents tables, returns the full content.

    Returns (content_markdown, newsletter_date).
    """
    loop = asyncio.get_event_loop()

    html = await loop.run_in_executor(None, gmail_ops.get_message_html_body, message_id)
    if not html:
        raise ToolError(f"Message {message_id} has no HTML body.")

    msg = await loop.run_in_executor(None, gmail_ops.get_message_content, message_id)
    newsletter_date = _parse_email_date(msg.get("received_at", ""))

    cfg = SUBSCRIPTIONS[source_key]

    if cfg["type"] == "email_listing":
        content = await _fetch_email_listing(
            html, source_key, newsletter_date, msg, cfg
        )
    else:
        content = await _fetch_email_content(
            html, source_key, newsletter_date, msg, cfg
        )

    return content, newsletter_date


_LISTING_PARSERS: dict[str, object] = {
    "medium": parse_medium_newsletter,
    "tldr": parse_tldr_newsletter,
    "tldr_data": parse_tldr_newsletter,
}


async def _fetch_email_listing(
    html: str,
    source_key: str,
    newsletter_date: date | None,
    msg: dict[str, str],
    cfg: dict | None = None,
) -> str:
    """Parse listing-based email, create content stubs, return listing."""
    loop = asyncio.get_event_loop()

    parser = _LISTING_PARSERS.get(source_key, parse_medium_newsletter)
    listings = parser(html)  # type: ignore[operator]
    if not listings:
        raise ToolError(
            "Could not extract article links. The email format may have changed."
        )

    # Resolve TLDR shortlinks to final destination URLs
    if source_key in ("tldr", "tldr_data"):
        listings = await loop.run_in_executor(None, resolve_shortlinks, listings)

    # Store email as newsletter record
    content_md = "\n".join(
        f"{i}. [{item.title}]({item.url})" for i, item in enumerate(listings, 1)
    )
    newsletter_id: int | None = None
    if newsletter_date:
        newsletter_id = await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_newsletter,
                source_key=source_key,
                newsletter_date=newsletter_date,
                subject=msg.get("subject", source_key),
                content_md=content_md,
            ),
        )

    # Create or update content stubs for each listing
    if newsletter_id is not None:
        for item in listings:
            content_id = store.make_content_id(source_key, item.url)
            _nl_id: int = newsletter_id

            _default_author = (cfg or {}).get("default_author", "")

            def _upsert_stub(
                _content_id: str = content_id,
                _newsletter_id: int = _nl_id,
                _url: str = item.url,
                _title: str = item.title,
                _author: str = item.author or _default_author,
                _nd: date | None = newsletter_date,
            ) -> None:
                store.upsert_content_stub(
                    content_id=_content_id,
                    newsletter_id=_newsletter_id,
                    source_key=source_key,
                    content_date=_nd,
                    title=_title,
                    author=_author,
                    url=_url,
                )

            await loop.run_in_executor(None, _upsert_stub)

    date_str = (
        f" (received {newsletter_date.strftime('%a %d %b %Y')})"
        if newsletter_date
        else ""
    )
    lines = [f"Found {len(listings)} articles{date_str}:\n"]
    for i, item in enumerate(listings, 1):
        entry = f"{i}. {item.title}\n   {item.url}"
        if item.snippet:
            entry += f"\n   {item.snippet}"
        lines.append(entry)
    return "\n".join(lines)


async def _fetch_email_content(
    html: str,
    source_key: str,
    newsletter_date: date | None,
    msg: dict[str, str],
    cfg: dict | None = None,
) -> str:
    """Parse content email, store, return markdown."""
    loop = asyncio.get_event_loop()

    content_md = ""
    web_url: str | None = None  # TODO: extract web view URL for other content emails

    # For The Batch: try fetching from web view URL via Jina first
    if source_key == "the_batch":
        web_url = extract_web_view_url(html)
        if web_url:
            result = await loop.run_in_executor(None, jina_fetch, web_url)
            content_md = result.content

    # Fall back to email HTML parsing
    if not content_md:
        if source_key == "the_batch":
            content_md = parse_the_batch_html(html)
        else:
            # Generic: return plain text body
            content_md = msg.get("body", "")

    if not content_md:
        raise ToolError(f"Could not parse content from {source_key} email.")

    # Store in both newsletters and contents tables
    if newsletter_date:
        subject = msg.get("subject", f"{source_key} - {newsletter_date.isoformat()}")
        newsletter_id = await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_newsletter,
                source_key=source_key,
                newsletter_date=newsletter_date,
                subject=subject,
                content_md=content_md,
            ),
        )

        content_id = store.make_content_id(source_key, newsletter_date.isoformat())
        await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_content_result,
                content_id=content_id,
                newsletter_id=newsletter_id,
                source_key=source_key,
                content_date=newsletter_date,
                title=subject,
                author=(cfg or {}).get("default_author", ""),
                content_md=content_md,
                scrape_status="full",
                url=web_url,
            ),
        )

    return content_md
