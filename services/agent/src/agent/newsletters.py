# src/agent/newsletters.py
# Newsletter config loading, resolution, and per-source fetch helpers.

from __future__ import annotations

import asyncio

from datetime import date, datetime
from pathlib import Path

import yaml

from core.gmail import ops as gmail_ops
from knowledge import batch_store, medium, raw_store, the_batch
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
        # Get the email received date for context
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

        articles = medium.parse_medium_newsletter(html)
        for a in articles:
            all_articles.append({"title": a.title, "url": a.url})
            # Insert stub row only if not already in store, so we don't
            # overwrite a previously fetched full article.
            existing = await loop.run_in_executor(
                None, raw_store.get_article_by_url, a.url
            )
            if existing is None:

                def _insert_stub(
                    url: str = a.url,
                    title: str = a.title,
                    nd: date | None = newsletter_date,
                ) -> None:
                    raw_store.upsert_article(
                        url=url,
                        title=title,
                        author="",
                        newsletter_date=nd,
                        raw_markdown="",
                        scrape_status="stub",
                    )

                await loop.run_in_executor(None, _insert_stub)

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
    """Handle The Batch: parse sections, persist to batch_store, return listing."""
    loop = asyncio.get_event_loop()
    all_sections: list[the_batch.BatchSection] = []
    for meta in emails[:2]:
        html = await loop.run_in_executor(
            None, gmail_ops.get_message_html_body, meta["id"]
        )
        if not html:
            continue
        sections = the_batch.parse_the_batch_html(html)
        msg = await loop.run_in_executor(
            None, gmail_ops.get_message_content, meta["id"]
        )
        newsletter_date = None
        if msg.get("received_at"):
            try:
                newsletter_date = datetime.strptime(
                    msg["received_at"], "%a %d %b %Y %H:%M UTC"
                ).date()
            except ValueError:
                pass
        for s in sections:
            s.newsletter_date = newsletter_date
        all_sections.extend(sections)

    if not all_sections:
        raise ToolError(f"Found {label} emails but could not parse any sections.")

    for s in all_sections:
        await loop.run_in_executor(None, batch_store.upsert_section, s)

    lines = [f"Found {len(all_sections)} section(s) in your {label}:\n"]
    for i, s in enumerate(all_sections, 1):
        preview = s.content_md[:200].replace("\n", " ").strip()
        lines.append(f"{i}. **{s.title}**\n   {preview}…")
    return "\n".join(lines)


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
