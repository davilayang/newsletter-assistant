# src/agent/newsletters.py
# Newsletter config loading, resolution, and per-source fetch helpers.

import asyncio
import functools

from datetime import date, datetime
from pathlib import Path

import yaml

from core.gmail import ops as gmail_ops
from knowledge import store
from knowledge.fetcher.jina import fetch as jina_fetch
from knowledge.parsers.medium import parse_medium_newsletter
from knowledge.parsers.the_batch import extract_web_view_url, parse_the_batch_html
from knowledge.parsers.tldr import (
    extract_view_online_url as extract_tldr_view_online_url,
)
from knowledge.parsers.tldr import (
    parse_tldr_markdown,
)
from livekit.agents import ToolError

_NEWSLETTERS_PATH = Path(__file__).parents[4] / "config" / "newsletters.yaml"


def _load_newsletters() -> dict[str, dict]:
    """Load newsletter registry from newsletters.yaml."""
    with _NEWSLETTERS_PATH.open() as f:
        return yaml.safe_load(f)


NEWSLETTERS: dict[str, dict] = _load_newsletters()


def _build_newsletter_names() -> str:
    """Build a speech-alias mapping table for the LLM system prompt."""
    lines: list[str] = []
    for key, cfg in NEWSLETTERS.items():
        aliases = cfg.get("speech_aliases", [cfg["label"]])
        aliases_str = " / ".join(f'"{a}"' for a in aliases)
        lines.append(f"  {aliases_str} → {key}")
    return "\n".join(lines)


NEWSLETTER_NAMES = _build_newsletter_names()


def resolve(name: str) -> tuple[str, dict] | None:
    """Return (canonical_key, config) for a given name, using fuzzy matching."""
    key = name.lower().strip()
    # TODO: Remove fuzzy matching, tool will handle the incorrect keys
    # and prompt LLM to use the right ones
    if key in NEWSLETTERS.keys():
        return key, NEWSLETTERS[key]
    for canonical, cfg in NEWSLETTERS.items():
        if key in canonical or canonical in key:
            return canonical, cfg
    return None


def _parse_email_date(received_at: str) -> date | None:
    if not received_at:
        return None
    try:
        return datetime.strptime(received_at, "%a %d %b %Y %H:%M UTC").date()
    except ValueError:
        return None


async def list_emails(
    source_key: str, query: str, max_results: int = 10
) -> list[dict[str, str]]:
    """List newsletter emails from Gmail with metadata.

    Returns a list of dicts with keys: message_id, subject, received_at, date.
    """
    loop = asyncio.get_event_loop()
    emails = await loop.run_in_executor(
        None,
        lambda: gmail_ops.list_messages(max_results=max_results, query=query),
    )
    if not emails:
        return []

    results: list[dict[str, str]] = []
    for meta in emails:
        msg = await loop.run_in_executor(
            None, gmail_ops.get_message_content, meta["id"]
        )
        email_date = _parse_email_date(msg.get("received_at", ""))
        results.append(
            {
                "message_id": meta["id"],
                "subject": msg.get("subject", ""),
                "received_at": msg.get("received_at", ""),
                "date": email_date.isoformat() if email_date else "",
                "source_key": source_key,
            }
        )
    return results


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

    cfg = NEWSLETTERS.get(source_key)
    nl_type = cfg.get("type", "content_email") if cfg else "content_email"

    if nl_type == "listing_based":
        content = await _fetch_listing_email(html, source_key, newsletter_date, msg)
    elif nl_type == "listing_based_web":
        content = await _fetch_listing_web_email(html, source_key, newsletter_date, msg)
    else:
        content = await _fetch_content_email(html, source_key, newsletter_date, msg)

    return content, newsletter_date


async def _fetch_listing_email(
    html: str,
    source_key: str,
    newsletter_date: date | None,
    msg: dict[str, str],
) -> str:
    """Parse listing-based email, create content stubs, return listing."""
    loop = asyncio.get_event_loop()

    listings = parse_medium_newsletter(html)
    if not listings:
        raise ToolError(
            "Could not extract article links. The email format may have changed."
        )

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
                subject=msg.get("subject", "Medium Daily Digest"),
                content_md=content_md,
            ),
        )

    # Create or update content stubs for each listing
    if newsletter_id is not None:
        for item in listings:
            content_id = store.make_content_id(source_key, item.url)
            _nl_id: int = newsletter_id

            def _upsert_stub(
                _content_id: str = content_id,
                _newsletter_id: int = _nl_id,
                _url: str = item.url,
                _title: str = item.title,
                _author: str = item.author,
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
        lines.append(f"{i}. {item.title}\n   {item.url}")
    return "\n".join(lines)


async def _fetch_listing_web_email(
    html: str,
    source_key: str,
    newsletter_date: date | None,
    msg: dict[str, str],
) -> str:
    """Extract View Online URL, fetch via Jina, parse into listings."""
    loop = asyncio.get_event_loop()

    web_url = extract_tldr_view_online_url(html)
    if not web_url:
        raise ToolError(
            "Could not find 'View Online' link in the email. "
            "The email format may have changed."
        )

    jina_content = await loop.run_in_executor(None, jina_fetch, web_url)
    if not jina_content:
        raise ToolError(f"Could not fetch the newsletter web page at {web_url}.")

    listings = parse_tldr_markdown(jina_content)

    if not listings:
        raise ToolError(
            "Could not extract article links from the newsletter web page. "
            "The page format may have changed."
        )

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

    # Create content stubs for each listing
    if newsletter_id is not None:
        for item in listings:
            content_id = store.make_content_id(source_key, item.url)
            _nl_id: int = newsletter_id

            def _upsert_stub(
                _content_id: str = content_id,
                _newsletter_id: int = _nl_id,
                _url: str = item.url,
                _title: str = item.title,
                _nd: date | None = newsletter_date,
            ) -> None:
                store.upsert_content_stub(
                    content_id=_content_id,
                    newsletter_id=_newsletter_id,
                    source_key=source_key,
                    content_date=_nd,
                    title=_title,
                    author="",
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


async def _fetch_content_email(
    html: str,
    source_key: str,
    newsletter_date: date | None,
    msg: dict[str, str],
) -> str:
    """Parse content email, store, return markdown."""
    loop = asyncio.get_event_loop()

    content_md = ""

    # For The Batch: try fetching from web view URL via Jina first
    if source_key == "the_batch":
        web_url = extract_web_view_url(html)
        if web_url:
            content_md = await loop.run_in_executor(None, jina_fetch, web_url)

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
                content_md=content_md,
                scrape_status="full",
            ),
        )

    return content_md
