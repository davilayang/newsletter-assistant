# agent/subscriptions/from_kp_queue.py
# kp_queue Notion-facing surface: listing (Status=Ready, Consumed=false)
# plus the per-item Consumed=true write-back. The queue.db cache lookup
# lives in knowledge/fetcher/kp_queue.py and flows through
# fetch_and_cache as tier `kp_queue_cache`.

import asyncio
import functools
import logging

from typing import Any

import httpx

from core.config import settings
from knowledge import store
from knowledge.fetcher.kp_queue import lookup_extracted_titles
from notion_client import APIResponseError
from notion_client import Client as NotionClient

from agent.subscriptions._pagination import (
    build_capped_header,
    build_listing_header,
)

logger = logging.getLogger(__name__)

__all__ = [
    "fetch_kp_queue_subscription",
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
    # kp's canonicalised URL (text prop) — the key the `kp_queue_cache`
    # drilldown matches on. Empty for rows kp hasn't triaged yet.
    canonical_url = _notion_text(props.get("Canonical URL", {}))
    return {
        "notion_page_id": page["id"],
        "url": url,
        "canonical_url": canonical_url,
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
        sorted by Created time DESC. ``Status`` is a native Notion
        ``status`` property (not ``select``) — must match kp's filter
        shape, else returns zero rows in prod.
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

    def list_consumed(self, *, page_size: int) -> list[dict[str, Any]]:
        """Return up to ``page_size`` Consumed=true rows sorted by
        Last edited time DESC. Used by the listing's topic-miss fallback
        so the agent can say "you already viewed X" instead of "no items
        match" when the user asks for something they previously drilled.
        """
        resp: Any = self.client.data_sources.query(
            data_source_id=settings.notion_queue_data_source_id,
            filter={"property": "Consumed", "checkbox": {"equals": True}},
            sorts=[{"timestamp": "last_edited_time", "direction": "descending"}],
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


async def _find_consumed_match(
    loop: asyncio.AbstractEventLoop, topic: str, *, max_results: int
) -> str | None:
    """Return a "you already viewed X" string if a Consumed row matches
    ``topic`` (Notion Name or kp's extracted_title); None otherwise.

    Best-effort: any Notion / queue.db error returns None so the caller
    falls back to the plain "no items match" message.
    """
    try:
        pages = await loop.run_in_executor(
            None,
            lambda: _notion_queue.list_consumed(page_size=min(max_results * 5, 100)),
        )
    except (APIResponseError, httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("_find_consumed_match: Notion query failed: %s", exc)
        return None
    rows = [r for r in (_row_from_notion(p) for p in pages) if r is not None]
    if not rows:
        return None
    kp_titles = await loop.run_in_executor(
        None,
        lambda: lookup_extracted_titles([r["notion_page_id"] for r in rows]),
    )
    topic_lower = topic.lower()
    matches = [
        r
        for r in rows
        if topic_lower in r["title"].lower()
        or (
            kp_titles.get(r["notion_page_id"], "")
            and topic_lower in kp_titles[r["notion_page_id"]].lower()
        )
    ]
    if not matches:
        return None
    head = matches[0]
    return (
        f"No Ready items match {topic!r}, but you already viewed: "
        f"{head['title']}. Ask me to fetch it again if you want a refresher."
    )


async def fetch_kp_queue_subscription(
    source_key: str,
    *,
    max_results: int = 10,
    topic: str | None = None,
    default_author: str = "",
    page: int = 1,
) -> str:
    """Query the Notion Queue DB, persist content stubs, and return a numbered
    listing of Status=Ready items.

    The Notion connection comes from `settings.notion_*` env vars; per-item
    drilldown into the local `queue.db` is handled by the
    ``kp_queue_cache`` fetcher tier (in ``knowledge.fetcher.kp_queue``)
    via the standard `fetch_and_cache` chain — not by this function.

    Pagination is server-side offset, capped by Notion's 100-row page_size
    limit. At max_results=10 the reachable ceiling is page 10; when Notion
    returns exactly 100 rows we can't know the true total, so the header
    admits the cap rather than inventing a `pages` count.

    On Notion API failure (network error, auth error, rate limit) returns a
    user-facing message rather than raising — the LLM should speak the
    failure to the user instead of silently retrying.
    """
    if page < 1:
        page = 1
    loop = asyncio.get_event_loop()
    if not _notion_queue.is_configured:
        return (
            "kp_queue is not configured — set NOTION_INTEGRATION_TOKEN, "
            "NOTION_QUEUE_DB_ID, and NOTION_QUEUE_DATA_SOURCE_ID in the "
            "environment to enable this source."
        )

    # Pull enough rows to cover the requested page plus topic-filter headroom.
    # 3× per-page rows preserves headroom for client-side topic shrinkage;
    # Notion caps page_size at 100, so deep pages hit the cap and the header
    # admits "can't reach further than this".
    page_size = min(max(page * max_results * 3, max_results), 100)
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
        # Catch-all so a Notion schema shift (KeyError / ValueError out of
        # the response parser) doesn't crash the voice session.
        logger.exception("fetch_kp_queue_subscription: unexpected error: %s", exc)
        return (
            f"Something's off with the {source_key} listing — check the "
            "logs. Try again later."
        )

    rows = [r for r in (_row_from_notion(p) for p in pages) if r is not None]

    # Cap hit when Notion returned exactly its max (100) — true total is unknown.
    cap_hit = len(pages) >= 100

    # Bulk-attach kp's inferred title so the topic filter matches either side.
    kp_titles = await loop.run_in_executor(
        None,
        lambda: lookup_extracted_titles([r["notion_page_id"] for r in rows]),
    )
    for r in rows:
        r["kp_title"] = kp_titles.get(r["notion_page_id"], "")

    total_unfiltered = len(rows)
    if topic:
        topic_lower = topic.lower()
        rows = [
            r
            for r in rows
            if topic_lower in r["title"].lower()
            or (r["kp_title"] and topic_lower in r["kp_title"].lower())
        ]

    total_matching = len(rows)
    start = (page - 1) * max_results
    end = start + max_results
    page_rows = rows[start:end]

    if not page_rows:
        if page > 1:
            suffix = f" matching {topic!r}" if topic else ""
            return (
                f"That's beyond the {source_key} queue{suffix} — "
                f"only {total_matching} items reachable."
            )
        # Page 1 with no rows — preserve the Consumed-peek behaviour.
        if topic and _notion_queue.is_configured:
            consumed_hit = await _find_consumed_match(
                loop, topic, max_results=max_results
            )
            if consumed_hit:
                return consumed_hit
        suffix = f" matching {topic!r}" if topic else ""
        return f"No {source_key} items found{suffix}."

    # Listing uses Notion `Name` (user-given) over kp's `extracted_title`
    # so the agent labels items by what the user typed in Notion.

    # Stub per item — same shape as RSS/YouTube, no newsletter row.
    # Store kp's canonical_url (not the Notion display URL) so a
    # youtu.be/?si= capture still hits the `kp_queue_cache` on drilldown
    # instead of re-fetching. Empty canonical → fall back to display URL.
    for row in page_rows:
        content_id = store.make_content_id(source_key, row["notion_page_id"])
        await loop.run_in_executor(
            None,
            functools.partial(
                store.upsert_content_stub,
                content_id=content_id,
                source_key=source_key,
                title=row["title"],
                newsletter_id=None,
                author=row["author"] or default_author,
                url=row["canonical_url"] or row["url"],
                content_origin="kp_queue",
            ),
        )

    # Header: when the Notion cap was hit AND no topic filter narrowed the
    # set, we can't claim a real total. Topic-filtered totals are honest
    # (filter ran client-side over the cap-bounded set).
    if cap_hit and not topic:
        header = build_capped_header(
            source_key=source_key,
            kind="items",
            page=page,
            max_results=max_results,
            page_slice_len=len(page_rows),
        )
    else:
        header = build_listing_header(
            source_key=source_key,
            kind="items",
            page=page,
            max_results=max_results,
            page_slice_len=len(page_rows),
            total_matching=total_matching,
            total_unfiltered=total_unfiltered,
            topic=topic,
        )
    lines = [header]
    for i, row in enumerate(page_rows, start + 1):
        content_id = store.make_content_id(source_key, row["notion_page_id"])
        entry = f"{i}. {row['title']}\n   id: {content_id}"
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
