# knowledge/fetcher/kp_queue.py
# `kp_queue_cache` fetcher tier — reads kp's local SQLite extraction cache
# and returns the composed Topic Card markdown when kp has already extracted
# the URL. Conforms to the standard tier contract:
#     Callable[[str], FetchResult]
# Configuration (queue.db path) comes from `settings.kp_queue_db_path`, not
# from per-call args — mirrors how `rapidapi` / `tavily` tiers read their
# API keys from settings and get gated via `_is_tier_available`.
#
# The corresponding subscription-side surface (Notion listing + `Consumed`
# write-back) lives in `agent/subscriptions/from_kp_queue.py`; that path
# decides *when* to prepend this tier to a fetch chain.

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
    """Open kp's queue.db in read-only mode (URI form enforces RO so we never
    accidentally write to kp's DB from NA)."""
    abs_path = Path(db_path).expanduser().resolve()
    uri = f"file:{abs_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def fetch(url: str) -> FetchResult:
    """Look up ``url`` in kp's queue.db and return the **raw** fetched
    content (kp's `raw_content` column) so NA's `raw_store.contents.content_md`
    holds the full body — `ask_about_content` can quote exact passages, no
    re-fetch needed.

    The Topic Card (kp's already-computed summary) is surfaced *separately*
    via :func:`load_extraction_md`, called from the source handler's
    `extract_override` hook so NA skips the sub-agent extract for kp_queue
    drilldowns. Splitting "raw body for storage" from "summary for the
    agent" keeps the tier contract clean and lets `ask_about_content` work.

    Path comes from ``settings.kp_queue_db_path`` — validated at boot
    (file must exist) and tier availability is gated by
    ``_is_tier_available`` upstream, so this body assumes a usable path.
    """
    row = _read_extracted_row(url)
    if isinstance(row, FetchResult):
        return row
    raw = row["raw_content"] or ""
    if not raw:
        return FetchResult(error="empty raw_content in kp queue")
    # Title comes from extraction_payload when present — gives NA a real
    # title without forcing a re-extract; falls back to empty so callers
    # still own the title-default convention.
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
    try:
        payload = json.loads(row["extraction_payload"] or "{}")
    except json.JSONDecodeError as exc:
        logger.warning(
            "kp_queue_cache.load_extraction_md: malformed payload for %s — %s",
            url,
            exc,
        )
        return None
    md = _compose_topic_card_md(payload)
    return md or None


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
