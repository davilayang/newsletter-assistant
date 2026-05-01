"""Extractions cache.

Runs ``sub_agent_call()`` once per ``(content_id, schema, prompt_version)``
combination, persists the result in ``raw_store.db``, replays from cache on
subsequent reads. Used by the ``extract://`` MCP resource so we never re-pay
LLM cost for an article we've already extracted.
"""

from __future__ import annotations

import json
import sqlite3

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from agent.sub_agent import sub_agent_call

EXTRACTION_PROMPT_VERSION = "v1"

SCHEMAS = ("claims", "quotes", "data", "conclusions")

_DDL = """
CREATE TABLE IF NOT EXISTS extractions (
    content_id      TEXT NOT NULL,
    schema          TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    payload         TEXT NOT NULL,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (content_id, schema, prompt_version)
);
"""

_SCHEMA_INSTRUCTIONS = {
    "claims": (
        "Extract the article's key claims as a JSON object: "
        '{"items": [{"text": "...", "confidence": 0.0-1.0, '
        '"supporting_quotes": ["..."]}]}. '
        "3-7 claims, ranked by importance."
    ),
    "quotes": (
        "Extract notable verbatim quotes as JSON: "
        '{"items": [{"text": "...", "speaker": "...optional"}]}. '
        "2-5 quotes max."
    ),
    "data": (
        "Extract numeric data, statistics, examples as JSON: "
        '{"items": [{"text": "...", "kind": "stat|example|case-study"}]}.'
    ),
    "conclusions": (
        "Extract the author's conclusions/recommendations as JSON: "
        '{"items": [{"text": "..."}]}. 1-4 items.'
    ),
}


@contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def ensure_table(db_path: Path) -> None:
    """Create the ``extractions`` table if it doesn't already exist."""
    with _connect(db_path) as conn:
        conn.executescript(_DDL)


def _read_cache(
    content_id: str, schema: str, prompt_version: str, db_path: Path
) -> dict | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT payload, created_at FROM extractions "
            "WHERE content_id = ? AND schema = ? AND prompt_version = ?",
            (content_id, schema, prompt_version),
        ).fetchone()
    if row is None:
        return None
    payload = json.loads(row["payload"])
    return {
        "article_id": content_id,
        "schema": schema,
        "extracted_at": row["created_at"],
        "items": payload.get("items", []),
    }


def _write_cache(
    content_id: str,
    schema: str,
    prompt_version: str,
    payload: dict,
    db_path: Path,
) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO extractions "
            "(content_id, schema, prompt_version, payload, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                content_id,
                schema,
                prompt_version,
                json.dumps(payload),
                datetime.now(timezone.utc).isoformat(),
            ),
        )


async def get_or_compute_extraction(
    content_id: str,
    schema: str,
    content_md: str,
    *,
    db_path: Path,
    prompt_version: str = EXTRACTION_PROMPT_VERSION,
) -> dict:
    """Return cached extraction or compute one via ``sub_agent_call``.

    Args:
        content_id: Composite content id (e.g. ``medium::aaa``).
        schema: One of :data:`SCHEMAS`.
        content_md: Markdown body to feed the sub-agent.
        db_path: Path to ``raw_store.db``.
        prompt_version: Version tag baked into the cache key.

    Returns:
        Dict with keys ``article_id``, ``schema``, ``extracted_at``, ``items``.
    """
    if schema not in SCHEMAS:
        raise ValueError(f"unknown schema {schema!r}; expected one of {SCHEMAS}")

    ensure_table(db_path)

    cached = _read_cache(content_id, schema, prompt_version, db_path)
    if cached is not None:
        return cached

    instruction = _SCHEMA_INSTRUCTIONS[schema] + (
        " Respond with ONLY the JSON object — no prose, no markdown fence."
    )

    result = await sub_agent_call(
        content=content_md,
        instruction=instruction,
        caller_name=f"extract:{schema}",
        temperature=0.2,
        max_completion_tokens=1500,
    )

    try:
        payload = json.loads(result.text)
    except json.JSONDecodeError:
        payload = {"items": [{"text": result.text}]}

    _write_cache(content_id, schema, prompt_version, payload, db_path)
    return {
        "article_id": content_id,
        "schema": schema,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "items": payload.get("items", []),
    }
