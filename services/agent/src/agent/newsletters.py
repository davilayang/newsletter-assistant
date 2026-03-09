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
    """Handle Medium newsletters: parse article cards and return listing."""
    loop = asyncio.get_event_loop()
    all_articles: list[dict[str, str]] = []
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

        articles = parse_medium_newsletter(html)
        for a in articles:
            all_articles.append({"title": a.title, "url": a.url})
            existing = await loop.run_in_executor(
                None, store.get_medium_article_by_url, a.url
            )
            if existing is None:

                def _insert_stub(
                    url: str = a.url,
                    title: str = a.title,
                    nd: date | None = newsletter_date,
                ) -> None:
                    store.upsert_medium_article(
                        url=url,
                        title=title,
                        author="",
                        newsletter_date=nd,
                        raw_markdown="",
                        scrape_status="stub",
                    )

                await loop.run_in_executor(None, _insert_stub)

        # Store email content as newsletter record
        content_md = "\n".join(
            f"{i}. [{a['title']}]({a['url']})" for i, a in enumerate(all_articles, 1)
        )
        if newsletter_date:
            await loop.run_in_executor(
                None,
                functools.partial(
                    store.upsert_newsletter,
                    source_key="medium",
                    newsletter_date=newsletter_date,
                    subject="Medium Daily Digest",
                    content_md=content_md,
                ),
            )

    if not all_articles:
        raise ToolError(
            f"Found {label} emails but could not extract article links. "
            "The email format may have changed."
        )

    date_str = (
        f" (received {received_date.strftime('%a %d %b %Y')})" if received_date else ""
    )
    lines = [f"Found {len(all_articles)} articles in your {label}{date_str}:\n"]
    for i, a in enumerate(all_articles, 1):
        lines.append(f"{i}. {a['title']}\n   {a['url']}")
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

        # Store as newsletter record
        if newsletter_date:
            await loop.run_in_executor(
                None,
                functools.partial(
                    store.upsert_newsletter,
                    source_key="the_batch",
                    newsletter_date=newsletter_date,
                    subject=msg.get("subject", f"The Batch - {newsletter_date}"),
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
