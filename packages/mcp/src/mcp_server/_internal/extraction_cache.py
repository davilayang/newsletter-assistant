"""Extractions cache.

Runs ``core.llm.call()`` once per ``(content_id, schema, prompt_version)``
combination, persists the result in ``raw_store.db``, replays from cache on
subsequent reads. Used by the ``extract://`` MCP resource so we never re-pay
LLM cost for an article we've already extracted.
"""

import json
import sqlite3

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import core.llm as _core_llm

from core.llm import call as llm_call


def _ensure_chain_builder() -> None:
    """Wire `core.llm`'s chain builder for MCP-standalone usage.

    When the MCP server is invoked inside the agent process (extractions
    triggered from agent code), `agent.tracing.init()` has already
    registered the chain builder. Standalone MCP (e.g. the FastMCP
    docker container that serves the `extract://` resource) has no such
    init, so we register the default lazily on first extraction call.

    The chain factory still lives in `agent/` (the layering rule that
    `mcp/` should not import `agent/` is unresolved at this layer —
    pyproject already declares the dep — but the import is at least
    isolated to this entry point and never touched by hot-path code.)
    """
    if _core_llm._chain_builder is not None:
        return
    from agent.model_factory import build_sub_agent_chain

    _core_llm.register_chain_builder(build_sub_agent_chain)


EXTRACTION_PROMPT_VERSION = "v1"

SCHEMAS = ("claims", "quotes", "data", "conclusions")

_TEMPLATE_DIR = Path(__file__).parent.parent / "prompt_templates"

# Framework instruction appended to every schema-specific extraction prompt.
_JSON_ONLY_TRAILER = " Respond with ONLY the JSON object — no prose, no markdown fence."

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


def _load_schema_instruction(schema: str) -> str:
    """Read the prompt template for a schema and append the JSON-only trailer."""
    text = (_TEMPLATE_DIR / f"extract_{schema}.txt").read_text().strip()
    return text + _JSON_ONLY_TRAILER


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
    """Return cached extraction or compute one via ``core.llm.call``.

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

    _ensure_chain_builder()

    instruction = _load_schema_instruction(schema)

    result = await llm_call(
        content=content_md,
        instruction=instruction,
        caller_name=f"extract:{schema}",
        temperature=0.2,
        max_completion_tokens=1500,
    )

    try:
        payload = json.loads(result.text)
    except json.JSONDecodeError:
        # Don't cache parse failures — that would poison the cache and force
        # callers to bump EXTRACTION_PROMPT_VERSION to retry. Return the
        # wrapped fallback to the current caller and let the next call retry.
        return {
            "article_id": content_id,
            "schema": schema,
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "items": [{"text": result.text}],
        }

    _write_cache(content_id, schema, prompt_version, payload, db_path)
    return {
        "article_id": content_id,
        "schema": schema,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "items": payload.get("items", []),
    }
