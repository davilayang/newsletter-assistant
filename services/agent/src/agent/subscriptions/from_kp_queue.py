# agent/subscriptions/from_kp_queue.py
# kp_queue subscription source.
#
# Listing comes from knowledge-pipeline's Notion Queue DB (filter Status=Ready,
# Consumed=false; sort by Created time DESC). Per-item content lookup
# checks kp's local queue.db cache (extracted_at IS NOT NULL) and
# returns the composed Topic Card markdown when present; the caller
# falls through to fetch_and_cache when this returns None.
#
# Notion API: reads + per-item `Consumed=true` write-back. Reuses kp's
# integration token + database/data-source ids (see core.config —
# NOTION_INTEGRATION_TOKEN, NOTION_QUEUE_DB_ID, NOTION_QUEUE_DATA_SOURCE_ID).

import asyncio
import functools
import json
import logging
import sqlite3

from pathlib import Path
from typing import Any

import httpx

from core.config import settings
from knowledge import store
from notion_client import APIResponseError
from notion_client import Client as NotionClient

from agent.subscriptions._identity import make_subscription_content_id

logger = logging.getLogger(__name__)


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
    queue_db_path: str,
    *,
    max_results: int = 10,
    topic: str | None = None,
    default_author: str = "",
) -> str:
    """Query the Notion Queue DB, persist content stubs, and return a numbered
    listing of Status=Ready items.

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


# ── Cache tier: kp queue.db lookup ────────────────────────────────────────────


_TOPIC_CARD_FIELDS: tuple[tuple[str, str], ...] = (
    ("core_mechanism", "Core mechanism"),
    ("best_example", "Best example"),
    ("second_example", "Second example"),
    ("transferable_pattern", "Transferable pattern"),
    ("main_tension", "Main tension"),
)


def _compose_topic_card_md(payload: dict[str, Any]) -> str:
    """Render a kp extraction_payload JSON object into Topic Card markdown.

    Mirrors the field order used by NA's sub-agent extract output so
    `ask_about_content` and downstream consumers see a consistent shape.
    """
    sections: list[str] = []
    title = payload.get("extracted_title") or ""
    if title:
        sections.append(f"# {title}")
    for key, label in _TOPIC_CARD_FIELDS:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            sections.append(f"## {label}\n\n{val.strip()}")
    tie_backs = payload.get("candidate_tie_backs")
    if isinstance(tie_backs, list) and tie_backs:
        bullets = "\n".join(f"- {t}" for t in tie_backs if str(t).strip())
        if bullets:
            sections.append(f"## Candidate tie-backs\n\n{bullets}")
    elif isinstance(tie_backs, str) and tie_backs.strip():
        sections.append(f"## Candidate tie-backs\n\n{tie_backs.strip()}")
    return "\n\n".join(sections)


# TODO: constructt as a client? or reuse ?
def _connect_ro(queue_db_path: str) -> sqlite3.Connection:
    """Open kp's queue.db in read-only mode. Uses URI form so SQLite enforces
    RO — we never want to write to kp's DB from NA."""
    abs_path = Path(queue_db_path).expanduser().resolve()
    uri = f"file:{abs_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def try_load_cached_extraction(url: str, queue_db_path: str) -> str | None:
    """Look up `url` in kp's queue.db. Return composed Topic Card markdown if
    kp already extracted the item, else None (caller falls through to its
    own fetch path).

    Matches on both `url` and `canonical_url` to handle redirect/normalisation
    drift between what NA sees and what kp stored.
    """
    try:
        with _connect_ro(queue_db_path) as conn:
            row = conn.execute(
                """
                SELECT extraction_payload
                FROM queue_items
                WHERE (url = ? OR canonical_url = ?)
                  AND extracted_at IS NOT NULL
                LIMIT 1
                """,
                (url, url),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        logger.warning(
            "try_load_cached_extraction: kp queue.db unreachable at %s — %s",
            queue_db_path,
            exc,
        )
        return None

    if row is None:
        return None

    try:
        payload = json.loads(row["extraction_payload"] or "{}")
    except json.JSONDecodeError as exc:
        logger.warning(
            "try_load_cached_extraction: malformed payload for %s — %s", url, exc
        )
        return None

    md = _compose_topic_card_md(payload)
    return md or None


def lookup_notion_page_id_for_url(url: str, queue_db_path: str) -> str | None:
    """Find the Notion page id kp stored for `url`. None if no triaged row
    exists (item was never in the kp queue — caller should skip the
    Consumed write-back)."""
    try:
        with _connect_ro(queue_db_path) as conn:
            row = conn.execute(
                """
                SELECT notion_page_id
                FROM queue_items
                WHERE url = ? OR canonical_url = ?
                LIMIT 1
                """,
                (url, url),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        logger.warning(
            "lookup_notion_page_id_for_url: kp queue.db unreachable at %s — %s",
            queue_db_path,
            exc,
        )
        return None
    return row["notion_page_id"] if row else None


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
