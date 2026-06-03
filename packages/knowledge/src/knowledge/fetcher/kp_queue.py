# knowledge/fetcher/kp_queue.py
# `kp_queue_cache` fetcher tier: returns kp's raw_content for the URL when
# kp has already extracted it; the precomputed Topic Card surfaces via
# load_extraction_md() for the source handler's extract_override hook.
# Config (queue.db path) comes from settings.kp_queue_db_path — same
# settings-driven pattern as rapidapi / tavily tiers.

import json
import logging
import sqlite3

from pathlib import Path
from typing import Any

from core.config import settings

from .data_models import FetchResult

logger = logging.getLogger(__name__)


_TOPIC_CARD_FIELDS: tuple[tuple[str, str], ...] = (
    ("core_mechanism", "Core mechanism"),
    ("best_example", "Best example"),
    ("second_example", "Second example"),
    ("transferable_pattern", "Transferable pattern"),
    ("main_tension", "Main tension"),
)


def _compose_topic_card_md(payload: dict[str, Any]) -> str:
    """Render a kp ``extraction_payload`` JSON object into Topic Card markdown.

    Field order mirrors NA's sub-agent extract output so ``ask_about_content``
    and downstream consumers see a consistent shape regardless of which side
    produced the extraction.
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


def _connect_ro(db_path: str) -> sqlite3.Connection:
    """Open kp's queue.db in read-only mode.

    Uses ``mode=ro&immutable=1``: ``ro`` enforces no writes from NA;
    ``immutable=1`` tells SQLite the file lives on a read-only mount and
    skips the journal/WAL-sidecar creation step. Without ``immutable=1``,
    SQLite fails with "unable to open database file" on prod where the
    bind-mount is RO (Hetzner agent container, observed 2026-06-03). Same
    fix shape as the datasette `-i` flag in `docker-compose.yml`.
    """
    abs_path = Path(db_path).expanduser().resolve()
    uri = f"file:{abs_path}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def fetch(url: str) -> FetchResult:
    """Return kp's raw_content for ``url`` so ``ask_about_content`` can
    quote exact passages later. Topic Card surfaces separately via
    :func:`load_extraction_md`."""
    row = _read_extracted_row(url)
    if isinstance(row, FetchResult):
        return row
    raw = row["raw_content"] or ""
    if not raw:
        return FetchResult(error="empty raw_content in kp queue")
    title = ""
    try:
        payload = json.loads(row["extraction_payload"] or "{}")
        title = payload.get("extracted_title") or ""
    except json.JSONDecodeError:
        pass
    return FetchResult(content=raw, title=title)


def _read_extracted_row(url: str) -> Any:
    """Pull the kp queue.db row for ``url`` with `extracted_at IS NOT NULL`.

    Returns a sqlite Row on hit, or a ``FetchResult(error=...)`` on miss /
    unreachable DB so the tier (and the handler's extract-override hook)
    can share a single error-shaped return contract.
    """
    db_path = settings.kp_queue_db_path
    try:
        with _connect_ro(db_path) as conn:
            row = conn.execute(
                """
                SELECT raw_content, extraction_payload, extracted_at
                FROM queue_items
                WHERE (url = ? OR canonical_url = ?)
                  AND extracted_at IS NOT NULL
                LIMIT 1
                """,
                (url, url),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        logger.warning("kp_queue_cache: queue.db unreachable at %s — %s", db_path, exc)
        return FetchResult(error=f"queue.db unreachable: {exc}")
    if row is None:
        return FetchResult(error="not in kp queue cache")
    return row


def load_extraction_md(url: str) -> str | None:
    """Return kp's composed Topic Card markdown for ``url``, or None if
    no extracted row exists. Used by the source-handler ``extract_override``
    hook so NA can skip the sub-agent extract when kp already did the work.
    """
    row = _read_extracted_row(url)
    if isinstance(row, FetchResult):
        return None
    return _compose_md_from_row(row)


def load_extraction_md_by_page_id(notion_page_id: str) -> str | None:
    """PK-keyed variant of :func:`load_extraction_md`. Used by the
    kp_queue source handler now that content_ids encode notion_page_id —
    skips the URL OR canonical_url full-table-scan in favour of an
    indexed PK seek.
    """
    row = _read_extracted_row_by_page_id(notion_page_id)
    if row is None:
        return None
    return _compose_md_from_row(row)


def _compose_md_from_row(row: sqlite3.Row) -> str | None:
    try:
        payload = json.loads(row["extraction_payload"] or "{}")
    except json.JSONDecodeError as exc:
        logger.warning("kp_queue_cache: malformed payload — %s", exc)
        return None
    md = _compose_topic_card_md(payload)
    return md or None


def _read_extracted_row_by_page_id(notion_page_id: str) -> sqlite3.Row | None:
    """PK-indexed sibling of :func:`_read_extracted_row`. Returns the row
    or None on miss / unreachable DB.
    """
    db_path = settings.kp_queue_db_path
    if not db_path:
        return None
    try:
        with _connect_ro(db_path) as conn:
            row = conn.execute(
                """
                SELECT raw_content, extraction_payload, extracted_at
                FROM queue_items
                WHERE notion_page_id = ? AND extracted_at IS NOT NULL
                """,
                (notion_page_id,),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        logger.warning(
            "kp_queue_cache._read_extracted_row_by_page_id: "
            "queue.db unreachable at %s — %s",
            db_path,
            exc,
        )
        return None
    return row


def lookup_extracted_titles(notion_page_ids: list[str]) -> dict[str, str]:
    """Return ``{notion_page_id: extracted_title}`` for the given page ids.

    Bulk lookup against queue.db so the kp_queue listing can filter by kp's
    inferred title in addition to the Notion ``Name`` property — Notion Name
    and kp's extracted title can diverge significantly for the same row.
    Items kp hasn't extracted yet are silently omitted.
    """
    if not notion_page_ids:
        return {}
    db_path = settings.kp_queue_db_path
    if not db_path:
        return {}
    placeholders = ",".join("?" * len(notion_page_ids))
    try:
        with _connect_ro(db_path) as conn:
            rows = conn.execute(
                f"""
                SELECT notion_page_id,
                       json_extract(extraction_payload, '$.extracted_title') AS extracted_title
                FROM queue_items
                WHERE notion_page_id IN ({placeholders})
                  AND extracted_at IS NOT NULL
                """,
                notion_page_ids,
            ).fetchall()
    except sqlite3.OperationalError as exc:
        logger.warning(
            "kp_queue_cache.lookup_extracted_titles: queue.db unreachable at %s — %s",
            db_path,
            exc,
        )
        return {}
    return {
        r["notion_page_id"]: r["extracted_title"] for r in rows if r["extracted_title"]
    }


def lookup_notion_page_id(url: str) -> str | None:
    """Find the Notion page id kp stored for ``url``. Returns None when no
    triaged row exists for that URL (caller should skip the ``Consumed``
    write-back). Used by the subscription layer's mark-consumed flow.
    """
    db_path = settings.kp_queue_db_path
    if not db_path:
        return None
    try:
        with _connect_ro(db_path) as conn:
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
            "kp_queue_cache.lookup_notion_page_id: queue.db unreachable at %s — %s",
            db_path,
            exc,
        )
        return None
    return row["notion_page_id"] if row else None
