# knowledge/fetcher/kp_queue.py
# `kp_queue_cache` fetcher tier: returns kp's raw_content for the URL when
# kp has already extracted it; the precomputed Topic Card surfaces via
# load_extraction_md() for the source handler's extract_override hook.
# Config (queue.db path) comes from settings.kp_queue_db_path — same
# settings-driven pattern as rapidapi / tavily tiers.
#
# Storage shape: kp moved from a single `extraction_payload` JSON column on
# `queue_items` to a per-call `extraction_calls` table (kp release 0.15.0,
# 2026-06-03). NA reads the latest `topic_card` row's `output` JSON, which
# carries the same field shape NA's own `TopicCard` schema produces — kp +
# NA mirror the schema byte-for-byte (see core.extraction.schemas).

import json
import logging
import sqlite3

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import settings
from core.extraction.schemas import Followups, TopicCard
from pydantic import ValidationError

from .data_models import FetchResult


@dataclass(frozen=True)
class KpExtractionArtifacts:
    """All three precomputed extraction outputs for a kp queue row.

    `topic_card_md`: rendered markdown for the LLM tool result (composed
    from the topic_card pydantic instance). `topic_card`: pydantic model
    for `_persist_topic_card`. `followups`: pydantic model for the chip
    publisher. Any of the latter two may be None if the corresponding
    `extraction_calls` row is missing or malformed; the caller skips that
    side-effect rather than aborting the whole drilldown.
    """

    topic_card_md: str
    topic_card: TopicCard | None
    followups: Followups | None


logger = logging.getLogger(__name__)


_TOPIC_CARD_FIELDS: tuple[tuple[str, str], ...] = (
    ("core_mechanism", "Core mechanism"),
    ("best_example", "Best example"),
    ("second_example", "Second example"),
    ("transferable_pattern", "Transferable pattern"),
    ("main_tension", "Main tension"),
)


def _compose_topic_card_md(payload: dict[str, Any]) -> str:
    """Render a `TopicCard`-shaped dict into Topic Card markdown.

    The dict shape matches `core.extraction.schemas.TopicCard.model_dump()`.
    kp persists this JSON as `extraction_calls.output` for `call_kind =
    'topic_card'`. Field order mirrors NA's sub-agent extract output so
    `ask_about_content` and downstream consumers see a consistent shape
    regardless of which side produced the extraction.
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


# Single-row lookup: queue_items + latest topic_card from extraction_calls.
# The correlated subquery picks the most-recent topic_card row per page id
# (LangGraph refinement loops can write multiple rows per call_kind; tiebreak
# on `id DESC` matches kp's `get_latest_extraction_calls`).
_SELECT_BY_URL = """
SELECT q.raw_content, q.extracted_at,
       (SELECT ec.output FROM extraction_calls ec
         WHERE ec.notion_page_id = q.notion_page_id
           AND ec.call_kind = 'topic_card'
         ORDER BY ec.extracted_at DESC, ec.id DESC
         LIMIT 1) AS topic_card_output
  FROM queue_items q
 WHERE (q.url = ? OR q.canonical_url = ?)
   AND q.extracted_at IS NOT NULL
 LIMIT 1
"""

_SELECT_BY_PAGE_ID = """
SELECT q.raw_content, q.extracted_at,
       (SELECT ec.output FROM extraction_calls ec
         WHERE ec.notion_page_id = q.notion_page_id
           AND ec.call_kind = 'topic_card'
         ORDER BY ec.extracted_at DESC, ec.id DESC
         LIMIT 1) AS topic_card_output
  FROM queue_items q
 WHERE q.notion_page_id = ?
   AND q.extracted_at IS NOT NULL
"""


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
    payload = _parse_topic_card_output(row["topic_card_output"])
    if payload:
        title = payload.get("extracted_title") or ""
    return FetchResult(content=raw, title=title)


def _parse_topic_card_output(output: str | None) -> dict[str, Any] | None:
    """Deserialize the latest topic_card row's `output` JSON.

    Returns None on missing row or malformed JSON — the caller treats both
    as "no Topic Card available" and falls back to raw content only.
    """
    if not output:
        return None
    try:
        return json.loads(output)
    except json.JSONDecodeError as exc:
        logger.warning("kp_queue_cache: malformed topic_card output — %s", exc)
        return None


def _read_extracted_row(url: str) -> Any:
    """Pull the kp queue.db row for ``url`` with `extracted_at IS NOT NULL`.

    Returns a sqlite Row on hit (with `raw_content`, `extracted_at`, and
    `topic_card_output` — the latter is the JSON-encoded TopicCard from the
    latest matching `extraction_calls` row, or None if kp ran an older
    extractor that didn't write a topic_card row), or a
    ``FetchResult(error=...)`` on miss / unreachable DB so the tier (and
    the handler's extract-override hook) can share a single error-shaped
    return contract.
    """
    db_path = settings.kp_queue_db_path
    try:
        with _connect_ro(db_path) as conn:
            row = conn.execute(_SELECT_BY_URL, (url, url)).fetchone()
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


_SELECT_ARTIFACTS_BY_PAGE_ID = """
SELECT
    (SELECT ec.output FROM extraction_calls ec
      WHERE ec.notion_page_id = q.notion_page_id
        AND ec.call_kind = 'topic_card'
      ORDER BY ec.extracted_at DESC, ec.id DESC
      LIMIT 1) AS topic_card_output,
    (SELECT ec.output FROM extraction_calls ec
      WHERE ec.notion_page_id = q.notion_page_id
        AND ec.call_kind = 'followups'
      ORDER BY ec.extracted_at DESC, ec.id DESC
      LIMIT 1) AS followups_output
  FROM queue_items q
 WHERE q.notion_page_id = ?
   AND q.extracted_at IS NOT NULL
"""


def load_kp_extraction_artifacts_by_page_id(
    notion_page_id: str,
) -> KpExtractionArtifacts | None:
    """Load topic_card markdown + typed TopicCard + typed Followups in one
    queue.db round-trip. Returns None when the page isn't extracted yet,
    when queue.db is unreachable, or when the latest `topic_card` row is
    missing / malformed (no point publishing chips without a Topic Card to
    pair them with for the per-turn injection). Followups alone being
    missing or malformed is tolerated — the chips slot just stays empty.
    """
    db_path = settings.kp_queue_db_path
    if not db_path:
        return None
    try:
        with _connect_ro(db_path) as conn:
            row = conn.execute(
                _SELECT_ARTIFACTS_BY_PAGE_ID, (notion_page_id,)
            ).fetchone()
    except sqlite3.OperationalError as exc:
        logger.warning(
            "kp_queue_cache.load_kp_extraction_artifacts_by_page_id: "
            "queue.db unreachable at %s — %s",
            db_path,
            exc,
        )
        return None
    if row is None:
        return None
    topic_payload = _parse_topic_card_output(row["topic_card_output"])
    if topic_payload is None:
        return None
    md = _compose_topic_card_md(topic_payload)
    if not md:
        return None
    topic_card = _validate_topic_card(row["topic_card_output"])
    followups = _validate_followups(row["followups_output"])
    return KpExtractionArtifacts(
        topic_card_md=md, topic_card=topic_card, followups=followups
    )


def _validate_topic_card(output: str | None) -> TopicCard | None:
    """Parse `extraction_calls.output` JSON into a TopicCard pydantic
    instance. Returns None on missing or schema-invalid output — the
    caller skips persistence in that case (e.g. legacy kp rows missing a
    required field shouldn't break the drilldown).
    """
    if not output:
        return None
    try:
        return TopicCard.model_validate_json(output)
    except ValidationError as exc:
        logger.warning("kp_queue_cache: TopicCard schema mismatch — %s", exc)
        return None


def _validate_followups(output: str | None) -> Followups | None:
    if not output:
        return None
    try:
        return Followups.model_validate_json(output)
    except ValidationError as exc:
        logger.warning("kp_queue_cache: Followups schema mismatch — %s", exc)
        return None


def _compose_md_from_row(row: sqlite3.Row) -> str | None:
    payload = _parse_topic_card_output(row["topic_card_output"])
    if payload is None:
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
            row = conn.execute(_SELECT_BY_PAGE_ID, (notion_page_id,)).fetchone()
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
    Items kp hasn't extracted yet (or for which the latest topic_card row
    is missing) are silently omitted.

    Reads `extracted_title` from the latest `topic_card` row in
    `extraction_calls` per page id. The correlated subquery picks the
    newest row per page (matches kp's `get_latest_extraction_calls`
    tiebreak: `extracted_at DESC, id DESC`).
    """
    if not notion_page_ids:
        return {}
    db_path = settings.kp_queue_db_path
    if not db_path:
        return {}
    placeholders = ",".join("?" * len(notion_page_ids))
    sql = f"""
        SELECT q.notion_page_id,
               json_extract((
                   SELECT ec.output FROM extraction_calls ec
                    WHERE ec.notion_page_id = q.notion_page_id
                      AND ec.call_kind = 'topic_card'
                    ORDER BY ec.extracted_at DESC, ec.id DESC
                    LIMIT 1
               ), '$.extracted_title') AS extracted_title
          FROM queue_items q
         WHERE q.notion_page_id IN ({placeholders})
           AND q.extracted_at IS NOT NULL
    """
    try:
        with _connect_ro(db_path) as conn:
            rows = conn.execute(sql, notion_page_ids).fetchall()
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
