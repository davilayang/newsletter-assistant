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

from agent.subscriptions import make_subscription_content_id

logger = logging.getLogger(__name__)

__all__ = [
    "fetch_kp_queue_subscription",
    "lookup_notion_page_id",
    "mark_consumed",
]


# ── Notion client ─────────────────────────────────────────────────────────────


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


class NotionQueueClient:
    """Lazy wrapper around the Notion SDK client for the kp Queue DB.

    Holds one connection-pooled `notion_client.Client` instance per
    process and exposes the two surfaces the kp_queue source needs:
    listing Status=Ready rows, and flipping Consumed=true post-drilldown.

    Configuration partial-ness is already rejected at boot
    (`core.config.Settings._validate_notion_config`); when none of the
    Notion env vars are set, ``is_configured`` is False and callers
    short-circuit instead of touching the SDK.
    """

    def __init__(self) -> None:
        self._client: NotionClient | None = None

    @property
    def is_configured(self) -> bool:
        # All-or-nothing — partial config is rejected by Settings.
        return bool(settings.notion_integration_token)

    @property
    def client(self) -> NotionClient:
        if self._client is None:
            self._client = NotionClient(auth=settings.notion_integration_token)
        return self._client

    def list_ready(self, *, page_size: int) -> list[dict[str, Any]]:
        """Return up to ``page_size`` Status=Ready, Consumed=false rows
        from the Queue data source, sorted by Created time DESC so the
        most-recently-added items come first.

        ``Status`` is a Notion native `status` property (not a `select`)
        — must match kp's filter shape in
        `knowledge-pipeline/packages/orchestrators/src/orchestrators/defs/shared/queue_resources.py`.
        Using `select` here would return zero rows in prod.
        """
        resp: Any = self.client.data_sources.query(
            data_source_id=settings.notion_queue_data_source_id,
            filter={
                "and": [
                    {"property": "Status", "status": {"equals": "Ready"}},
                    {"property": "Consumed", "checkbox": {"equals": False}},
                ]
            },
            sorts=[{"timestamp": "created_time", "direction": "descending"}],
            page_size=page_size,
        )
        return list(resp.get("results", []))

    def mark_consumed(self, notion_page_id: str) -> None:
        """Set Consumed=true on the given Queue row. Best-effort: logs
        and swallows API errors so a Notion outage doesn't break the
        fetch path."""
        try:
            self.client.pages.update(
                page_id=notion_page_id,
                properties={"Consumed": {"checkbox": True}},
            )
        except (APIResponseError, httpx.HTTPError, httpx.TimeoutException) as exc:
            logger.warning(
                "NotionQueueClient.mark_consumed: update failed for %s — %s",
                notion_page_id,
                exc,
            )


# Module-level singleton — Notion SDK clients are reusable and benefit
# from HTTP connection pooling across calls.
_notion_queue = NotionQueueClient()


# ── Listing path ──────────────────────────────────────────────────────────────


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
    if not _notion_queue.is_configured:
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
            None, lambda: _notion_queue.list_ready(page_size=page_size)
        )
    except (APIResponseError, httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("fetch_kp_queue_subscription: Notion query failed: %s", exc)
        return (
            f"Couldn't reach the {source_key} (Notion) right now "
            "(network error or rate-limit). Try again in a minute."
        )
    except Exception as exc:
        # Belt-and-braces: a schema shift on the Notion side (e.g. property
        # type rename) would surface as ValueError / KeyError out of the
        # response parser — would otherwise crash the voice session. Log
        # loudly so the failure is debuggable, surface a user-facing string.
        logger.exception("fetch_kp_queue_subscription: unexpected error: %s", exc)
        return (
            f"Something's off with the {source_key} listing — check the "
            "logs. Try again later."
        )

    rows = [r for r in (_row_from_notion(p) for p in pages) if r is not None]

    if topic:
        topic_lower = topic.lower()
        rows = [r for r in rows if topic_lower in r["title"].lower()]

    rows = rows[:max_results]
    if not rows:
        suffix = f" matching {topic!r}" if topic else ""
        return f"No {source_key} items found{suffix}."

    # Listing titles come from Notion `Name` (user-set at capture time) —
    # not kp's `extracted_title`. The user discovers items by the name
    # they put in Notion; the listing matches that mental model. The
    # cognitive gap between Notion-named listing and the kp-extracted
    # Topic Card shown on drilldown is informative ("this 'Google Maps'
    # video is really about Dijkstra's algorithm"), not confusing.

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
    if not _notion_queue.is_configured:
        logger.debug("mark_consumed: Notion env not configured; skip")
        return
    _notion_queue.mark_consumed(notion_page_id)
