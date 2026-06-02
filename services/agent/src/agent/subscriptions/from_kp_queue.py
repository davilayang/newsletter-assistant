# agent/subscriptions/from_kp_queue.py
# kp_queue subscription source — Notion-facing surface only.
#
# Listing comes from knowledge-pipeline's Notion Queue DB (filter
# Status=Ready, Consumed=false; sort by Created time DESC). The cache-tier
# lookup against kp's local queue.db lives in
# `knowledge/fetcher/kp_queue.py` and reaches `fetch_subscription_item`
# through the standard `fetch_and_cache` tier chain
# (tier name: `kp_queue_cache`).
#
# Notion API: reads + per-item `Consumed=true` write-back. Reuses kp's
# integration token + database/data-source ids (see core.config —
# NOTION_INTEGRATION_TOKEN, NOTION_QUEUE_DB_ID, NOTION_QUEUE_DATA_SOURCE_ID).

import asyncio
import functools
import logging

from typing import Any

import httpx

from core.config import settings
from knowledge import store
from knowledge.fetcher.kp_queue import lookup_notion_page_id
from notion_client import APIResponseError
from notion_client import Client as NotionClient

from agent.subscriptions._identity import make_subscription_content_id

logger = logging.getLogger(__name__)

__all__ = [
    "fetch_kp_queue_subscription",
    "lookup_notion_page_id",
    "mark_consumed",
]


# ── Notion client ─────────────────────────────────────────────────────────────


# TODO: Should raise erorr if those .env is not set? or just do so at config_loader?
def _notion_client() -> NotionClient | None:
    """Return a configured Notion client, or None if env is incomplete.

    All three env vars (integration token, DB id, data-source id) are
    required to talk to the Queue DB; missing any → caller surfaces a
    user-facing config error.
    """
    if not (
        settings.notion_integration_token
        and settings.notion_queue_db_id
        and settings.notion_queue_data_source_id
    ):
        return None
    return NotionClient(auth=settings.notion_integration_token)


def _notion_text(prop: dict[str, Any]) -> str:
    """Extract plain text from a Notion title or rich_text property."""
    parts = prop.get("title") or prop.get("rich_text") or []
    return "".join(p.get("plain_text", "") for p in parts)


def _row_from_notion(page: dict[str, Any]) -> dict[str, Any] | None:
    """Pull the fields the agent needs out of a Notion page result.

    Returns None if URL is missing — a Queue row with no URL is not
    actionable for the subscription path.
    """
    props = page.get("properties", {})
    url_prop = props.get("URL", {})
    url = url_prop.get("url") or ""
    if not url:
        return None
    name = _notion_text(props.get("Name", {})) or "(untitled)"
    author = _notion_text(props.get("Author", {}))
    content_type = (props.get("Content Type", {}).get("select") or {}).get("name") or ""
    return {
        "notion_page_id": page["id"],
        "url": url,
        "title": name,
        "author": author,
        "content_type": content_type,
    }


# ── Listing path ──────────────────────────────────────────────────────────────


# TODO: construct as a client class?
def _query_ready_items(client: NotionClient, page_size: int) -> list[dict[str, Any]]:
    """Query the Notion Queue data source for Status=Ready, Consumed=false rows.

    Sorts by Created time DESC so the listing surfaces most-recently-added
    items first. The Consumed checkbox must exist on the database — see the
    `kp_queue` setup notes for the one-time Notion UI step.
    """
    resp: Any = client.data_sources.query(
        data_source_id=settings.notion_queue_data_source_id,
        filter={
            "and": [
                {"property": "Status", "select": {"equals": "Ready"}},
                {"property": "Consumed", "checkbox": {"equals": False}},
            ]
        },
        sorts=[{"timestamp": "created_time", "direction": "descending"}],
        page_size=page_size,
    )
    return list(resp.get("results", []))


async def fetch_kp_queue_subscription(
    source_key: str,
    *,
    max_results: int = 10,
    topic: str | None = None,
    default_author: str = "",
) -> str:
    """Query the Notion Queue DB, persist content stubs, and return a numbered
    listing of Status=Ready items.

    The Notion connection comes from `settings.notion_*` env vars; per-item
    drilldown into the local `queue.db` is handled by the
    ``kp_queue_cache`` fetcher tier (in ``knowledge.fetcher.kp_queue``)
    via the standard `fetch_and_cache` chain — not by this function.

    On Notion API failure (network error, auth error, rate limit) returns a
    user-facing message rather than raising — the LLM should speak the
    failure to the user instead of silently retrying.
    """
    loop = asyncio.get_event_loop()
    client = _notion_client()
    if client is None:
        return (
            "kp_queue is not configured — set NOTION_INTEGRATION_TOKEN, "
            "NOTION_QUEUE_DB_ID, and NOTION_QUEUE_DATA_SOURCE_ID in the "
            "environment to enable this source."
        )

    # Notion query: pull more than we need so a topic filter has rows to whittle.
    # 3× max_results is a cheap upper bound; Notion caps page_size at 100.
    page_size = min(max(max_results * 3, max_results), 100)
    try:
        pages = await loop.run_in_executor(
            None, lambda: _query_ready_items(client, page_size)
        )
    except (APIResponseError, httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("fetch_kp_queue_subscription: Notion query failed: %s", exc)
        return (
            f"Couldn't reach the {source_key} (Notion) right now "
            "(network error or rate-limit). Try again in a minute."
        )

    rows = [r for r in (_row_from_notion(p) for p in pages) if r is not None]

    if topic:
        topic_lower = topic.lower()
        rows = [r for r in rows if topic_lower in r["title"].lower()]

    rows = rows[:max_results]
    if not rows:
        suffix = f" matching {topic!r}" if topic else ""
        return f"No {source_key} items found{suffix}."

    # Persist one content stub per item — same shape as RSS/YouTube. No
    # newsletter row; content_origin tags the row's origin so downstream
    # tools can distinguish kp_queue items in raw_store.
    for row in rows:
        content_id = make_subscription_content_id(source_key, row["url"])
        await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_content_stub,
                content_id=content_id,
                source_key=source_key,
                title=row["title"],
                newsletter_id=None,
                author=row["author"] or default_author,
                url=row["url"],
                content_origin="kp_queue",
            ),
        )

    lines = [f"Latest {len(rows)} {source_key} items:\n"]
    for i, row in enumerate(rows, 1):
        entry = f"{i}. {row['title']}\n   {row['url']}"
        if row["content_type"]:
            entry += f"\n   [{row['content_type']}]"
        lines.append(entry)
    return "\n".join(lines)


# ── Write-back: flip Consumed=true on Notion ──────────────────────────────────


def mark_consumed(notion_page_id: str) -> None:
    """Set Consumed=true on the given Notion Queue row. Best-effort: logs and
    swallows API errors so a Notion outage doesn't break the fetch path."""
    client = _notion_client()
    if client is None:
        logger.debug("mark_consumed: Notion env not configured; skip")
        return
    try:
        client.pages.update(
            page_id=notion_page_id,
            properties={"Consumed": {"checkbox": True}},
        )
    except (APIResponseError, httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning(
            "mark_consumed: Notion update failed for %s — %s", notion_page_id, exc
        )
