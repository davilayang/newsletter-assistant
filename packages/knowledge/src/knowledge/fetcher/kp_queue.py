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

    `narrative_md` (required): kp's narrative call — the richest of the three
    outputs (numbers, verbatim quotes, named entities). The LLM tool result
    (the spoken drilldown intro), matching what NA's own sources deliver.
    When kp wrote no narrative row there is no artifact to surface —
    `load_kp_extraction_artifacts_by_page_id` returns None and the caller
    falls through to a live extraction through kp's `/v1/extract` rather than
    speaking the terse card.
    `topic_card` (optional): pydantic model for `_persist_topic_card` (the
    next-turn Topic Card injection). `followups` (optional): pydantic model
    for the chip publisher. Either may be None if its `extraction_calls` row
    is missing or malformed; the caller skips that side-effect rather than
    aborting the whole drilldown.
    """

    narrative_md: str
    topic_card: TopicCard | None = None
    followups: Followups | None = None
    topic_card_label: str = ""


logger = logging.getLogger(__name__)


def _connect_ro(db_path: str) -> sqlite3.Connection:
    """Open kp's queue.db in read-only mode, reading through the live WAL.

    Uses ``mode=ro`` to connect with read-only mode
    """
    abs_path = Path(db_path).expanduser().resolve()

    # `immutable` read is disabled, which could lead to database locking
    # and missing recent records (before checkpoints merged)
    uri = f"file:{abs_path}?mode=ro"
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


def fetch(url: str) -> FetchResult:
    """Return kp's raw_content for ``url`` so ``ask_about_content`` can
    quote exact passages later. The Topic Card surfaces separately via
    :func:`load_kp_extraction_artifacts_by_page_id` (the handler's
    extract-override path)."""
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
      LIMIT 1) AS followups_output,
    (SELECT ec.output FROM extraction_calls ec
      WHERE ec.notion_page_id = q.notion_page_id
        AND ec.call_kind = 'narrative'
      ORDER BY ec.extracted_at DESC, ec.id DESC
      LIMIT 1) AS narrative_output,
    (SELECT ec.schema_name FROM extraction_calls ec
      WHERE ec.notion_page_id = q.notion_page_id
        AND ec.call_kind = 'narrative'
      ORDER BY ec.extracted_at DESC, ec.id DESC
      LIMIT 1) AS narrative_schema_name,
    (SELECT ec.prompt_label FROM extraction_calls ec
      WHERE ec.notion_page_id = q.notion_page_id
        AND ec.call_kind = 'topic_card'
      ORDER BY ec.extracted_at DESC, ec.id DESC
      LIMIT 1) AS topic_card_prompt_label
  FROM queue_items q
 WHERE q.notion_page_id = ?
   AND q.extracted_at IS NOT NULL
"""


def load_kp_extraction_artifacts_by_page_id(
    notion_page_id: str,
) -> KpExtractionArtifacts | None:
    """Load kp's narrative markdown + typed TopicCard + typed Followups in one
    queue.db round-trip. Returns None when the page isn't extracted yet, when
    queue.db is unreachable, or when the latest `narrative` row is missing /
    empty — narrative is the required artifact (the spoken intro), so with no
    narrative there is nothing to surface and the caller falls through to a
    live extraction through kp's `/v1/extract`.

    Degraded-mode contract — `topic_card` and `followups` are best-effort:
    each is None when its row is missing OR parses but fails pydantic schema
    validation. The narrative still ships in that case; only the corresponding
    side-effect (Topic Card persistence / chip publish) is skipped.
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
    # The narrative is the required artifact: no narrative row means there is
    # nothing to speak, so return None and let the caller fall through to a
    # live kp extraction rather than surfacing the terse Topic Card.
    narrative_md = _narrative_text(
        row["narrative_output"], row["narrative_schema_name"]
    )
    if not narrative_md:
        return None
    # Topic Card + Followups are best-effort — either may be None (missing or
    # schema-invalid row); the caller skips that side-effect.
    topic_card = _validate_topic_card(row["topic_card_output"])
    followups = _validate_followups(row["followups_output"])
    return KpExtractionArtifacts(
        narrative_md=narrative_md,
        topic_card=topic_card,
        followups=followups,
        topic_card_label=row["topic_card_prompt_label"] or "",
    )


def _narrative_text(output: str | None, schema_name: str | None) -> str:
    """The narrative row's stored text, whichever shape kp wrote it in.

    kp wrote the narrative as the plain headed text the voice agent reads, and
    now writes json instead — one key per section. The agent still reads prose,
    so the json is rendered straight back into the same headed sections here.

    `extraction_calls.schema_name` is the discriminator and needs no coordination
    to interpret: NULL on every narrative row kp wrote before the change, the
    schema's name after it. Only a missing one means markdown; every other value
    is read as json. The distinction is load-bearing rather than pedantic,
    because the markdown branch speaks the column verbatim: were a blank string
    to take it, a json row stored with one would be read aloud as braces and
    quotes. Read as json instead, a row that will not parse fails closed like any
    other. Returns "" when there is no usable narrative, which the caller treats
    as no narrative at all.
    """
    if not isinstance(output, str):
        return ""
    if schema_name is None:
        return output.strip()
    try:
        sections = json.loads(output)
    except json.JSONDecodeError as exc:
        # Speaking raw json would be worse than speaking nothing: the caller
        # falls through to a live kp extraction, which still produces a narrative.
        logger.warning(
            "kp_queue_cache: narrative claims %s but is not json — %s", schema_name, exc
        )
        return ""
    return render_narrative_sections(sections)


def render_narrative_sections(sections: object) -> str:
    """The headed prose for one narrative's sections, or "" if any is unreadable.

    Shared by both ways a narrative reaches this repo — read back from kp's
    queue.db, or returned live by the extraction service. Returns "" rather than
    partial prose: the agent would read a gap without being able to say so.

    Takes `object` because neither caller can promise a dict — one reads a
    sqlite value, the other an unvalidated HTTP body. kp stored this section as
    markdown before json, so the wrong type really arrives.
    """
    if not isinstance(sections, dict):
        logger.warning(
            "narrative is a %s, expected an object of sections",
            type(sections).__name__,
        )
        return ""
    off_contract = [k for k, v in sections.items() if not _is_renderable(v)]
    if off_contract:
        logger.warning(
            "narrative sections %s are not text the agent can read",
            ", ".join(sorted(off_contract)),
        )
        return ""
    return _render_sections(sections)


def _is_renderable(value: Any) -> bool:
    """Is this a value the cross-repo contract allows — text with something in it?

    The contract admits two wire types: a non-blank string, or a non-empty list
    of them. The producer's own model enforces that before writing, so nothing
    else should ever arrive — but the row is a sqlite value and this is the last
    thing between it and an agent that reads aloud whatever it is handed. The
    failures are not loud: an empty list renders a header with nothing under it,
    which the agent reads as a source that had nothing to say rather than as a
    broken row, and a null renders as the word `None` in the middle of prose.
    """
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value) and all(isinstance(v, str) and v.strip() for v in value)
    return False


def _render_sections(sections: dict[str, Any]) -> str:
    """`{"some_section": "..."}` -> `"Some section:\n..."`, one section per key.

    Deliberately generic over whatever keys are present, deriving each header
    from its key rather than holding a list of section names. The producer owns
    which sections exist and changes them without a release here; a hard-coded
    list — or pydantic validation against a mirrored model, which drops
    undeclared keys — would silently swallow a new one. Which sections there are
    and what each guarantees is the cross-repo narrative contract, in the
    data-context-builder hub under `documents/knowledge-os/contracts/`. This
    repo names sections in exactly one place, the main agent prompt, and nowhere
    in code.

    Two rules, both keyed on the value's type and never on a section name: a
    list is numbered and its header carries the entry count, a scalar renders
    as-is. knowledge-pipeline applies the same two when rendering its own model,
    and the repos share no code for it — the rules matching is the only thing
    stopping one narrative coming out as two different texts. The count is what
    the agent subtracts against, so that a walkthrough of part of a section is
    not delivered as the whole of it.
    """
    rendered = []
    for key, value in sections.items():
        header = key.replace("_", " ").capitalize()
        if isinstance(value, list):
            header = f"{header} ({len(value)})"
            body = "\n".join(f"{i}. {v}" for i, v in enumerate(value, 1))
        else:
            body = str(value)
        rendered.append(f"{header}:\n{body}")
    return "\n\n".join(rendered)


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
