# src/agent/newsletters.py
# Newsletter config loading, resolution, and per-source fetch helpers.

from __future__ import annotations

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
from livekit.agents import ToolError

_NEWSLETTERS_PATH = Path(__file__).parents[4] / "config" / "newsletters.yaml"


def _load_newsletters() -> dict[str, dict]:
    """Load newsletter registry from newsletters.yaml."""
    with _NEWSLETTERS_PATH.open() as f:
        return yaml.safe_load(f)


NEWSLETTERS: dict[str, dict] = _load_newsletters()
NEWSLETTER_NAMES = ", ".join(f'"{k}"' for k in NEWSLETTERS)


def resolve(name: str) -> tuple[str, dict] | None:
    """Return (canonical_key, config) for a given name, using fuzzy matching."""
    key = name.lower().strip()
    if key in NEWSLETTERS:
        return key, NEWSLETTERS[key]
    for canonical, cfg in NEWSLETTERS.items():
        if key in canonical or canonical in key:
            return canonical, cfg
    return None


async def fetch_medium(emails: list[dict[str, str]], label: str) -> str:
    """Handle Medium newsletters: parse listing cards and return listing."""
    loop = asyncio.get_event_loop()
    all_listings: list[dict[str, str]] = []
    received_date: date | None = None
    for meta in emails[:3]:
        html = await loop.run_in_executor(
            None, gmail_ops.get_message_html_body, meta["id"]
        )
        if not html:
            continue
        msg = await loop.run_in_executor(
            None, gmail_ops.get_message_content, meta["id"]
        )
        newsletter_date: date | None = None
        if msg.get("received_at"):
            try:
                newsletter_date = datetime.strptime(
                    msg["received_at"], "%a %d %b %Y %H:%M UTC"
                ).date()
            except ValueError:
                pass
        if newsletter_date and received_date is None:
            received_date = newsletter_date

        listings = parse_medium_newsletter(html)
        for item in listings:
            all_listings.append({"title": item.title, "url": item.url})

        # Store email as newsletter record and create content stubs
        content_md = "\n".join(
            f"{i}. [{entry['title']}]({entry['url']})"
            for i, entry in enumerate(all_listings, 1)
        )
        newsletter_id: int | None = None
        if newsletter_date:
            newsletter_id = await loop.run_in_executor(
                None,
                functools.partial(
                    store.upsert_newsletter,
                    source_key="medium",
                    newsletter_date=newsletter_date,
                    subject="Medium Daily Digest",
                    content_md=content_md,
                ),
            )

        # Create content stubs for each listing
        for item in listings:
            content_id = store.make_content_id("medium", item.url)
            existing = await loop.run_in_executor(
                None, store.get_content_by_id, content_id
            )
            if existing is None and newsletter_id is not None:
                _nl_id: int = newsletter_id

                def _insert_stub(
                    _content_id: str = content_id,
                    _newsletter_id: int = _nl_id,
                    _url: str = item.url,
                    _title: str = item.title,
                    _nd: date | None = newsletter_date,
                ) -> None:
                    store.upsert_content(
                        content_id=_content_id,
                        newsletter_id=_newsletter_id,
                        source_key="medium",
                        content_date=_nd,
                        title=_title,
                        content_md="",
                        url=_url,
                        scrape_status="pending",
                    )

                await loop.run_in_executor(None, _insert_stub)

    if not all_listings:
        raise ToolError(
            f"Found {label} emails but could not extract article links. "
            "The email format may have changed."
        )

    date_str = (
        f" (received {received_date.strftime('%a %d %b %Y')})" if received_date else ""
    )
    lines = [f"Found {len(all_listings)} articles in your {label}{date_str}:\n"]
    for i, entry in enumerate(all_listings, 1):
        lines.append(f"{i}. {entry['title']}\n   {entry['url']}")
    return "\n".join(lines)


async def fetch_the_batch(emails: list[dict[str, str]], label: str) -> str:
    """Handle The Batch: fetch via web view URL or parse email, persist, return content."""
    loop = asyncio.get_event_loop()
    content_parts: list[str] = []

    for meta in emails[:2]:
        html = await loop.run_in_executor(
            None, gmail_ops.get_message_html_body, meta["id"]
        )
        if not html:
            continue

        msg = await loop.run_in_executor(
            None, gmail_ops.get_message_content, meta["id"]
        )
        newsletter_date: date | None = None
        if msg.get("received_at"):
            try:
                newsletter_date = datetime.strptime(
                    msg["received_at"], "%a %d %b %Y %H:%M UTC"
                ).date()
            except ValueError:
                pass

        # Try Jina fetch from web view URL first
        content_md = ""
        web_url = extract_web_view_url(html)
        if web_url:
            content_md = await loop.run_in_executor(None, jina_fetch, web_url)

        # Fall back to email HTML parsing
        if not content_md:
            content_md = parse_the_batch_html(html)

        if not content_md:
            continue

        # Store as newsletter record and content item
        if newsletter_date:
            newsletter_id = await loop.run_in_executor(
                None,
                functools.partial(
                    store.upsert_newsletter,
                    source_key="the_batch",
                    newsletter_date=newsletter_date,
                    subject=msg.get("subject", f"The Batch - {newsletter_date}"),
                    content_md=content_md,
                ),
            )

            content_id = store.make_content_id("the_batch", newsletter_date.isoformat())
            await loop.run_in_executor(
                None,
                functools.partial(
                    store.upsert_content,
                    content_id=content_id,
                    newsletter_id=newsletter_id,
                    source_key="the_batch",
                    content_date=newsletter_date,
                    title=msg.get("subject", f"The Batch - {newsletter_date}"),
                    content_md=content_md,
                ),
            )

        content_parts.append(content_md)

    if not content_parts:
        raise ToolError(f"Found {label} emails but could not parse any content.")

    # Return a summary for the voice agent
    full_content = "\n\n---\n\n".join(content_parts)
    # Truncate for voice context
    return f"Here is your latest {label} newsletter:\n\n{full_content[:6000]}"


async def fetch_generic(emails: list[dict[str, str]], label: str) -> str:
    """Handle generic newsletters: return plain text body."""
    loop = asyncio.get_event_loop()
    parts: list[str] = []
    for meta in emails[:2]:
        msg = await loop.run_in_executor(
            None, gmail_ops.get_message_content, meta["id"]
        )
        if not msg.get("body"):
            continue
        header = "\n".join(
            filter(
                None,
                [
                    f"Subject: {msg['subject']}" if msg.get("subject") else "",
                    f"Received: {msg['received_at']}" if msg.get("received_at") else "",
                ],
            )
        )
        body = msg["body"][:4_000]
        parts.append(f"{header}\n\n{body}" if header else body)

    if not parts:
        raise ToolError(f"Found {label} emails but could not extract content.")

    return f"Here is your latest {label} newsletter:\n\n" + "\n\n---\n\n".join(parts)
