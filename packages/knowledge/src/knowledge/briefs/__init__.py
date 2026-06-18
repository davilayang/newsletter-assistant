# src/knowledge/briefs/__init__.py
# Brief lifecycle store — data/briefs.db.
#
# Tables (per ai-plannings/2026-06-10_mcp-exit-ramp-substrate.md §2):
#   briefs                 — One row per brief; body frozen after save.
#   brief_content_links    — Side index: (brief_id, content_id) pairs, auto-
#                            populated on save_brief. Primary lookup path for
#                            briefs://by-content/<id>; avoids JSON1 scan.
#   brief_runs             — One row per CLI consumption attempt of a brief.
#   brief_run_events       — Append-only event log per run (the ledger).
#   brief_artifacts        — CLI outputs registered against a brief.
#   followups              — Pre-brief flagged items the voice agent or user
#                            wants to come back to.
#   extraction_revisions   — CLI-time revisions to voice-time extractions.
#                            See DDL comment below for the topic_attrs duplication
#                            trade-off.
#   voice_eval_findings    — Reducer output: grouped voice_eval artifacts by
#                            (extraction_prompt_label, failure_mode).
#   note_provenance        — Provenance of saved notes (note_id → session +
#                            source_turns + content_ids). session_id is a
#                            cross-DB reference to data/sessions.db and is NOT
#                            FK-enforced; validate at the save_note write path.
#
# Views:
#   v_brief_summary               — Per-brief artifact_count + event_count +
#                                   days_to_execute. Feeds 30-day instrumentation.
#   v_voice_eval_open_findings    — Open findings with age_days. Feeds closure-
#                                   rate metric.
#   v_stale_runs                  — In-progress runs with last_event_at >2h ago.
#                                   Catches silently-abandoned CLI sessions.

import json
import sqlite3
import threading

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from core.config import settings

from knowledge._db import _connect as _open_connection

DB_PATH: Path = settings.paths.briefs_db


# ── DDL ───────────────────────────────────────────────────────────────────────

_CREATE_BRIEFS = """
CREATE TABLE IF NOT EXISTS briefs (
    brief_id          TEXT PRIMARY KEY,
    title             TEXT NOT NULL,
    slug              TEXT NOT NULL,
    body              TEXT NOT NULL,
    question          TEXT NOT NULL,
    content_ids       TEXT NOT NULL,
    target_path       TEXT,
    citations         TEXT,
    opening_moves     TEXT,
    related_artifacts TEXT,
    status            TEXT NOT NULL DEFAULT 'published',
    drafted_at        TIMESTAMP NOT NULL,
    published_at      TIMESTAMP,
    claimed_at        TIMESTAMP,
    claimed_by        TEXT,
    executed_at       TIMESTAMP,
    superseded_by     TEXT REFERENCES briefs(brief_id),
    abandoned_reason  TEXT,
    CHECK (length(claimed_by) IS NULL OR length(claimed_by) <= 128),
    CHECK (json_array_length(content_ids) <= 25)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_briefs_drafted_slug
    ON briefs(date(drafted_at), slug);
CREATE INDEX IF NOT EXISTS idx_briefs_status ON briefs(status);
CREATE INDEX IF NOT EXISTS idx_briefs_drafted_at ON briefs(drafted_at DESC);
"""

_CREATE_BRIEF_CONTENT_LINKS = """
CREATE TABLE IF NOT EXISTS brief_content_links (
    brief_id   TEXT NOT NULL REFERENCES briefs(brief_id) ON DELETE CASCADE,
    content_id TEXT NOT NULL,
    PRIMARY KEY (brief_id, content_id)
);
CREATE INDEX IF NOT EXISTS idx_brief_content_links_content
    ON brief_content_links(content_id);
"""

_CREATE_BRIEF_RUNS = """
CREATE TABLE IF NOT EXISTS brief_runs (
    run_id         TEXT PRIMARY KEY,
    brief_id       TEXT NOT NULL REFERENCES briefs(brief_id),
    started_at     TIMESTAMP NOT NULL,
    ended_at       TIMESTAMP,
    last_event_at  TIMESTAMP,
    run_status     TEXT NOT NULL DEFAULT 'in_progress',
    device_id      TEXT
);
CREATE INDEX IF NOT EXISTS idx_brief_runs_brief ON brief_runs(brief_id);
CREATE INDEX IF NOT EXISTS idx_brief_runs_in_progress
    ON brief_runs(run_status, last_event_at)
    WHERE run_status = 'in_progress';
"""

# retention: no policy in v1; reassess at 100k rows (~decade at 5 briefs/week
# × 30 events/consumption). Per data-engineer review.
_CREATE_BRIEF_RUN_EVENTS = """
CREATE TABLE IF NOT EXISTS brief_run_events (
    event_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT NOT NULL REFERENCES brief_runs(run_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    refs       TEXT,
    summary    TEXT,
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_brief_run_events_run_ts
    ON brief_run_events(run_id, ts);
"""

_CREATE_BRIEF_ARTIFACTS = """
CREATE TABLE IF NOT EXISTS brief_artifacts (
    artifact_id INTEGER PRIMARY KEY AUTOINCREMENT,
    brief_id    TEXT NOT NULL REFERENCES briefs(brief_id) ON DELETE CASCADE,
    run_id      TEXT REFERENCES brief_runs(run_id),
    kind        TEXT NOT NULL,
    payload     TEXT NOT NULL,
    uri         TEXT NOT NULL,
    summary     TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_brief_artifacts_brief
    ON brief_artifacts(brief_id);
CREATE INDEX IF NOT EXISTS idx_brief_artifacts_brief_kind
    ON brief_artifacts(brief_id, kind);
"""

_CREATE_FOLLOWUPS = """
CREATE TABLE IF NOT EXISTS followups (
    followup_id        TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL,
    turn_index         INTEGER,
    text               TEXT NOT NULL,
    content_ids        TEXT,
    status             TEXT NOT NULL DEFAULT 'open',
    promoted_brief_id  TEXT REFERENCES briefs(brief_id),
    created_at         TIMESTAMP NOT NULL,
    resolved_at        TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_followups_status ON followups(status);
"""

# extraction_revisions: CLI-time revisions to voice-time extractions.
# Dominant write path = improve_extraction(eval_finding_id=...) from the
# voice_eval closure loop; the table is neutral storage so ambient CLI
# re-extractions, batch reprocesses, and multi-angle re-extractions land
# here too.
#
# For topic_card schema: revisions here DUPLICATE the bitemporal writes to
# raw_store.topic_attrs from voice-time extraction. The voice-time read path
# queries extraction_revisions first (latest by created_at), then falls back
# to raw_store.topic_attrs WHERE valid_to IS NULL. See packages/mcp/README.md
# decision tree.
_CREATE_EXTRACTION_REVISIONS = """
CREATE TABLE IF NOT EXISTS extraction_revisions (
    revision_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id         TEXT NOT NULL,
    schema             TEXT NOT NULL,
    new_extraction     TEXT NOT NULL,
    model_used         TEXT NOT NULL,
    source_kind        TEXT NOT NULL,
    source_uri         TEXT,
    eval_finding_id    INTEGER REFERENCES voice_eval_findings(finding_id),
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_extraction_revisions_content_schema
    ON extraction_revisions(content_id, schema, created_at DESC);
"""

# sample_content_ids: capped at 50 most-recent by the reducer (§2.10). Full
# audit trail stays in brief_artifacts WHERE kind = 'voice_eval'.
_CREATE_VOICE_EVAL_FINDINGS = """
CREATE TABLE IF NOT EXISTS voice_eval_findings (
    finding_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_prompt_label TEXT NOT NULL,
    failure_mode            TEXT NOT NULL,
    severity                TEXT NOT NULL,
    frequency               INTEGER NOT NULL,
    sample_content_ids      TEXT NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'open',
    actioned_by             TEXT,
    wont_fix_reason         TEXT,
    first_seen              TEXT NOT NULL,
    last_seen               TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_eval_findings_dedup
    ON voice_eval_findings(extraction_prompt_label, failure_mode);
"""

_CREATE_NOTE_PROVENANCE = """
CREATE TABLE IF NOT EXISTS note_provenance (
    note_id      TEXT PRIMARY KEY,
    date         TEXT NOT NULL,
    file_path    TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    source_turns TEXT,
    content_ids  TEXT,
    span         TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_note_provenance_date_session
    ON note_provenance(date, session_id);
"""

_CREATE_V_BRIEF_SUMMARY = """
CREATE VIEW IF NOT EXISTS v_brief_summary AS
SELECT
    brief_id,
    title,
    status,
    drafted_at,
    executed_at,
    julianday(executed_at) - julianday(drafted_at) AS days_to_execute,
    (SELECT count(*) FROM brief_artifacts ba
     WHERE ba.brief_id = briefs.brief_id) AS artifact_count,
    (SELECT count(*) FROM brief_run_events bre
     JOIN brief_runs br ON bre.run_id = br.run_id
     WHERE br.brief_id = briefs.brief_id) AS event_count
FROM briefs;
"""

_CREATE_V_VOICE_EVAL_OPEN_FINDINGS = """
CREATE VIEW IF NOT EXISTS v_voice_eval_open_findings AS
SELECT
    finding_id,
    extraction_prompt_label,
    failure_mode,
    severity,
    frequency,
    first_seen,
    julianday('now') - julianday(first_seen) AS age_days
FROM voice_eval_findings
WHERE status = 'open';
"""

_CREATE_V_STALE_RUNS = """
CREATE VIEW IF NOT EXISTS v_stale_runs AS
SELECT
    run_id,
    brief_id,
    started_at,
    last_event_at,
    julianday('now') - julianday(last_event_at) AS idle_days
FROM brief_runs
WHERE run_status = 'in_progress'
  AND last_event_at IS NOT NULL
  AND julianday(last_event_at) < julianday('now', '-2 hours');
"""


# ── Dataclasses ───────────────────────────────────────────────────────────────


@dataclass
class BriefRow:
    """One row from the `briefs` table — the brief itself."""

    brief_id: str = field(metadata={"description": "UUID v7. Immutable primary key."})
    title: str = field(metadata={"description": "Mutable display title."})
    slug: str = field(
        metadata={
            "description": (
                "Display handle locked at draft time; unique per (drafted_at "
                "date, slug). Not identity — dereference by brief_id."
            )
        }
    )
    body: str = field(
        metadata={
            "description": (
                "Markdown body. Frozen after save_brief — no update path. "
                "Revisions ship as new briefs that supersede the prior."
            )
        }
    )
    question: str = field(metadata={"description": "The brief's primary question."})
    content_ids: list[str] = field(
        metadata={
            "description": (
                "Content ids referenced by the brief. Capped at 25 by "
                "table CHECK (matches content://batch limit)."
            )
        }
    )
    status: str = field(
        metadata={
            "description": (
                "published | claimed | executed | abandoned | superseded. "
                "Transitions validated by briefs.state_machine."
            )
        }
    )
    drafted_at: datetime = field(
        metadata={"description": "ISO 8601 UTC; brief draft timestamp."}
    )
    target_path: str | None = field(
        default=None,
        metadata={
            "description": (
                "Optional target repo / file path the brief points the CLI at."
            )
        },
    )
    citations: list[str] | None = field(
        default=None,
        metadata={"description": "Optional list of citation strings."},
    )
    opening_moves: list[str] | None = field(
        default=None,
        metadata={
            "description": ("Optional list of first-read suggestions for the CLI.")
        },
    )
    related_artifacts: list[dict] | None = field(
        default=None,
        metadata={
            "description": ("Optional [{uri, why}] hints to prior briefs / artefacts.")
        },
    )
    published_at: datetime | None = field(
        default=None,
        metadata={"description": "ISO 8601 UTC; first published."},
    )
    claimed_at: datetime | None = field(
        default=None,
        metadata={"description": "ISO 8601 UTC; CLI claimed for execution."},
    )
    claimed_by: str | None = field(
        default=None,
        metadata={
            "description": (
                "Free-form caller identifier; capped at 128 chars by CHECK."
            )
        },
    )
    executed_at: datetime | None = field(
        default=None,
        metadata={"description": "ISO 8601 UTC; terminal — execution done."},
    )
    superseded_by: str | None = field(
        default=None,
        metadata={
            "description": ("When status='superseded', brief_id of the replacement.")
        },
    )
    abandoned_reason: str | None = field(
        default=None,
        metadata={
            "description": (
                "When status='abandoned', free-form reason from the caller."
            )
        },
    )


# ── Connection + lazy init ────────────────────────────────────────────────────


_briefs_tables_initialised: set[Path] = set()
_briefs_init_lock = threading.Lock()


@contextmanager
def _connect(db_path: Path | None = None) -> Generator[sqlite3.Connection, None, None]:
    """Wrap `_db._connect` with per-DB-file briefs-side DDL initialisation.

    Holds the init lock through DDL so concurrent first-callers (e.g. from
    run.io_bound's ThreadPoolExecutor) don't race past the "already
    initialised" check before tables actually exist.
    """
    path = db_path if db_path is not None else DB_PATH
    with _open_connection(path) as conn:
        with _briefs_init_lock:
            if path not in _briefs_tables_initialised:
                conn.executescript(
                    _CREATE_BRIEFS
                    + _CREATE_BRIEF_CONTENT_LINKS
                    + _CREATE_BRIEF_RUNS
                    + _CREATE_BRIEF_RUN_EVENTS
                    + _CREATE_BRIEF_ARTIFACTS
                    + _CREATE_FOLLOWUPS
                    + _CREATE_VOICE_EVAL_FINDINGS
                    + _CREATE_EXTRACTION_REVISIONS
                    + _CREATE_NOTE_PROVENANCE
                    + _CREATE_V_BRIEF_SUMMARY
                    + _CREATE_V_VOICE_EVAL_OPEN_FINDINGS
                    + _CREATE_V_STALE_RUNS
                )
                _briefs_tables_initialised.add(path)
        yield conn


# ── Brief CRUD ────────────────────────────────────────────────────────────────


def save_brief(
    brief_id: str,
    *,
    title: str,
    slug: str,
    body: str,
    question: str,
    content_ids: list[str],
    target_path: str | None = None,
    citations: list[str] | None = None,
    opening_moves: list[str] | None = None,
    related_artifacts: list[dict] | None = None,
    db_path: Path | None = None,
) -> None:
    """Persist a new brief at status='published' and populate brief_content_links.

    Single transaction. Brief body is frozen after this call — there is no
    update_brief_body path (per §1.5).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO briefs "
            "(brief_id, title, slug, body, question, content_ids, target_path, "
            "citations, opening_moves, related_artifacts, status, drafted_at, "
            "published_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'published', ?, ?)",
            (
                brief_id,
                title,
                slug,
                body,
                question,
                json.dumps(content_ids),
                target_path,
                json.dumps(citations) if citations is not None else None,
                json.dumps(opening_moves) if opening_moves is not None else None,
                json.dumps(related_artifacts)
                if related_artifacts is not None
                else None,
                now,
                now,
            ),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO brief_content_links (brief_id, content_id) "
            "VALUES (?, ?)",
            [(brief_id, cid) for cid in content_ids],
        )


def _row_to_brief(row: sqlite3.Row) -> BriefRow:
    return BriefRow(
        brief_id=row["brief_id"],
        title=row["title"],
        slug=row["slug"],
        body=row["body"],
        question=row["question"],
        content_ids=json.loads(row["content_ids"]),
        status=row["status"],
        drafted_at=datetime.fromisoformat(row["drafted_at"]),
        target_path=row["target_path"],
        citations=json.loads(row["citations"]) if row["citations"] else None,
        opening_moves=json.loads(row["opening_moves"])
        if row["opening_moves"]
        else None,
        related_artifacts=json.loads(row["related_artifacts"])
        if row["related_artifacts"]
        else None,
        published_at=datetime.fromisoformat(row["published_at"])
        if row["published_at"]
        else None,
        claimed_at=datetime.fromisoformat(row["claimed_at"])
        if row["claimed_at"]
        else None,
        claimed_by=row["claimed_by"],
        executed_at=datetime.fromisoformat(row["executed_at"])
        if row["executed_at"]
        else None,
        superseded_by=row["superseded_by"],
        abandoned_reason=row["abandoned_reason"],
    )


def get_brief(brief_id: str, db_path: Path | None = None) -> BriefRow | None:
    """Return a single brief by id, or None if not found."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM briefs WHERE brief_id = ?", (brief_id,)
        ).fetchone()
    if row is None:
        return None
    return _row_to_brief(row)


def briefs_by_content(content_id: str, db_path: Path | None = None) -> list[BriefRow]:
    """Return all briefs referencing `content_id`, regardless of status.

    Uses brief_content_links — avoids JSON1 scan of briefs.content_ids.
    """
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT b.* FROM briefs b "
            "JOIN brief_content_links l ON l.brief_id = b.brief_id "
            "WHERE l.content_id = ? "
            "ORDER BY b.drafted_at DESC",
            (content_id,),
        ).fetchall()
    return [_row_to_brief(r) for r in rows]


# ── Lifecycle transitions ────────────────────────────────────────────────────


def update_brief_status(
    brief_id: str,
    target_status: str,
    *,
    claimed_by: str | None = None,
    run_summary: str | None = None,
    abandoned_reason: str | None = None,
    superseded_by: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Transition a brief's status.

    Validates source → target against briefs.state_machine and target-specific
    required fields:
        claimed     → requires claimed_by
        executed    → requires run_summary
        abandoned   → requires abandoned_reason
        superseded  → requires superseded_by

    `run_summary` is consumed for validation only; it is intentionally NOT
    persisted to a column (the lifecycle row stays compact). Callers that
    want the run summary persisted should record it via record_brief_run_event
    or register a `finding` / `note` artifact.
    """
    from knowledge.briefs.state_machine import validate_transition

    if target_status == "claimed" and not claimed_by:
        raise ValueError("claimed_by is required for transition to 'claimed'")
    if target_status == "executed" and not run_summary:
        raise ValueError("run_summary is required for transition to 'executed'")
    if target_status == "abandoned" and not abandoned_reason:
        raise ValueError("abandoned_reason is required for transition to 'abandoned'")
    if target_status == "superseded" and not superseded_by:
        raise ValueError("superseded_by is required for transition to 'superseded'")

    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM briefs WHERE brief_id = ?", (brief_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"brief not found: {brief_id}")
        validate_transition(row["status"], target_status)

        if target_status == "claimed":
            conn.execute(
                "UPDATE briefs SET status = ?, claimed_at = ?, claimed_by = ? "
                "WHERE brief_id = ?",
                (target_status, now, claimed_by, brief_id),
            )
        elif target_status == "executed":
            conn.execute(
                "UPDATE briefs SET status = ?, executed_at = ? " "WHERE brief_id = ?",
                (target_status, now, brief_id),
            )
        elif target_status == "abandoned":
            conn.execute(
                "UPDATE briefs SET status = ?, abandoned_reason = ? "
                "WHERE brief_id = ?",
                (target_status, abandoned_reason, brief_id),
            )
        elif target_status == "superseded":
            conn.execute(
                "UPDATE briefs SET status = ?, superseded_by = ? " "WHERE brief_id = ?",
                (target_status, superseded_by, brief_id),
            )


# ── brief_runs + brief_run_events ────────────────────────────────────────────


def start_brief_run(
    brief_id: str,
    *,
    device_id: str | None = None,
    db_path: Path | None = None,
) -> str:
    """Open a new brief_run for the given brief; return the run_id.

    Caller is the agentic CLI claiming a brief for execution. `device_id`
    is freeform for v1 (no enforcement) — a multi-device future replaces
    it with structured caller identity.
    """
    from uuid import uuid4

    now = datetime.now(tz=timezone.utc).isoformat()
    run_id = str(uuid4())
    with _connect(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM briefs WHERE brief_id = ?", (brief_id,)
        ).fetchone()
        if exists is None:
            raise LookupError(f"brief not found: {brief_id}")
        conn.execute(
            "INSERT INTO brief_runs "
            "(run_id, brief_id, started_at, run_status, device_id) "
            "VALUES (?, ?, ?, 'in_progress', ?)",
            (run_id, brief_id, now, device_id),
        )
    return run_id


def record_brief_run_event(
    run_id: str,
    *,
    event_type: str,
    refs: list[str] | None = None,
    summary: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Append an event to a brief_run and bump last_event_at.

    Returns the inserted event_id. Both writes happen in one transaction
    so the SLA `v_stale_runs` view sees consistent state.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM brief_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if exists is None:
            raise LookupError(f"brief_run not found: {run_id}")
        cur = conn.execute(
            "INSERT INTO brief_run_events "
            "(run_id, event_type, refs, summary, ts) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                run_id,
                event_type,
                json.dumps(refs) if refs is not None else None,
                summary,
                now,
            ),
        )
        conn.execute(
            "UPDATE brief_runs SET last_event_at = ? WHERE run_id = ?",
            (now, run_id),
        )
        return int(cur.lastrowid or 0)


def get_brief_run(run_id: str, db_path: Path | None = None) -> dict | None:
    """Return the run + its chronological event list, or None if missing."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM brief_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return None
        events = conn.execute(
            "SELECT * FROM brief_run_events WHERE run_id = ? " "ORDER BY ts, event_id",
            (run_id,),
        ).fetchall()
    return {
        "run_id": row["run_id"],
        "brief_id": row["brief_id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "last_event_at": row["last_event_at"],
        "run_status": row["run_status"],
        "device_id": row["device_id"],
        "events": [
            {
                "event_id": e["event_id"],
                "event_type": e["event_type"],
                "refs": json.loads(e["refs"]) if e["refs"] else None,
                "summary": e["summary"],
                "ts": e["ts"],
            }
            for e in events
        ],
    }


# ── brief_artifacts ──────────────────────────────────────────────────────────


def register_artifact(
    *,
    brief_id: str,
    kind: str,
    payload: dict,
    uri: str,
    summary: str,
    run_id: str | None = None,
    force: bool = False,
    db_path: Path | None = None,
) -> int:
    """Register a CLI output against a brief; return the artifact_id.

    For operational kinds (pr / finding / child_brief / voice_eval) the
    payload is validated against the schema in briefs.artifacts.

    Briefs in a terminal state (executed / abandoned / superseded) reject
    new artifacts unless `force=True` is passed for corrective writes.
    """
    from knowledge.briefs.artifacts import validate_artifact_payload
    from knowledge.briefs.state_machine import TERMINAL_STATES

    validate_artifact_payload(kind, payload)
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM briefs WHERE brief_id = ?", (brief_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"brief not found: {brief_id}")
        if row["status"] in TERMINAL_STATES and not force:
            raise ValueError(
                f"cannot register artifact against terminal-state brief "
                f"(status={row['status']!r}); pass force=True for a "
                "corrective write"
            )
        cur = conn.execute(
            "INSERT INTO brief_artifacts "
            "(brief_id, run_id, kind, payload, uri, summary, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                brief_id,
                run_id,
                kind,
                json.dumps(payload),
                uri,
                summary,
                now,
            ),
        )
        return int(cur.lastrowid or 0)


def get_brief_artifacts(
    brief_id: str,
    *,
    kind: str | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """Return artifacts registered against `brief_id`, newest first.

    Optional `kind` filter narrows to a single artifact kind.
    """
    with _connect(db_path) as conn:
        if kind is not None:
            rows = conn.execute(
                "SELECT * FROM brief_artifacts "
                "WHERE brief_id = ? AND kind = ? "
                "ORDER BY created_at DESC, artifact_id DESC",
                (brief_id, kind),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM brief_artifacts WHERE brief_id = ? "
                "ORDER BY created_at DESC, artifact_id DESC",
                (brief_id,),
            ).fetchall()
    return [
        {
            "artifact_id": r["artifact_id"],
            "brief_id": r["brief_id"],
            "run_id": r["run_id"],
            "kind": r["kind"],
            "payload": json.loads(r["payload"]),
            "uri": r["uri"],
            "summary": r["summary"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


# ── list_briefs ──────────────────────────────────────────────────────────────


_LIST_BRIEFS_LIMIT_CAP = 200


def list_briefs(
    *,
    status: str | None = None,
    since: str | None = None,
    content_id: str | None = None,
    limit: int = 50,
    db_path: Path | None = None,
) -> list[BriefRow]:
    """Return briefs matching the given filters, newest first.

    `status` accepts a single value or comma-separated list (e.g.
    'published,abandoned'). `since` is an ISO date / datetime string;
    rows with drafted_at < since are excluded. `content_id` filters via
    brief_content_links (no JSON1 scan). `limit` is capped at 200.
    """
    effective_limit = min(max(1, limit), _LIST_BRIEFS_LIMIT_CAP)
    clauses: list[str] = []
    params: list = []
    join = ""

    if status is not None:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if statuses:
            placeholders = ",".join("?" * len(statuses))
            clauses.append(f"b.status IN ({placeholders})")
            params.extend(statuses)

    if since is not None:
        clauses.append("b.drafted_at >= ?")
        params.append(since)

    if content_id is not None:
        join = "JOIN brief_content_links l ON l.brief_id = b.brief_id"
        clauses.append("l.content_id = ?")
        params.append(content_id)

    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    sql = (
        "SELECT DISTINCT b.* FROM briefs b "
        f"{join}{where} "
        "ORDER BY b.drafted_at DESC LIMIT ?"
    )
    params.append(effective_limit)

    with _connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_brief(r) for r in rows]


# ── improve_extraction → extraction_revisions ────────────────────────────────


def improve_extraction(
    *,
    content_id: str,
    schema: str,
    new_extraction: dict,
    model_used: str,
    source_kind: str = "cli_session",
    source_uri: str | None = None,
    eval_finding_id: int | None = None,
    db_path: Path | None = None,
) -> int:
    """Persist a CLI-time revision to a voice-time extraction.

    Returns the new revision_id. When `eval_finding_id` is provided, the
    corresponding `voice_eval_findings.status` flips from 'open' to
    'actioned' in the same transaction — closing the voice_eval loop.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO extraction_revisions "
            "(content_id, schema, new_extraction, model_used, source_kind, "
            "source_uri, eval_finding_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                content_id,
                schema,
                json.dumps(new_extraction),
                model_used,
                source_kind,
                source_uri,
                eval_finding_id,
                now,
            ),
        )
        if eval_finding_id is not None:
            conn.execute(
                "UPDATE voice_eval_findings "
                "SET status = 'actioned', actioned_by = ? "
                "WHERE finding_id = ?",
                (str(cur.lastrowid), eval_finding_id),
            )
        return int(cur.lastrowid or 0)


# ── voice_eval_findings (reducer upsert) ─────────────────────────────────────


def upsert_voice_eval_finding(
    *,
    extraction_prompt_label: str,
    failure_mode: str,
    severity: str,
    sample_content_ids: list[str],
    db_path: Path | None = None,
) -> int:
    """Idempotent upsert keyed on (extraction_prompt_label, failure_mode).

    On insert: starts with frequency=1, first_seen=last_seen=now.
    On conflict: increments frequency, refreshes last_seen, overwrites
    severity and sample_content_ids (the reducer is authoritative for both).

    Returns the finding_id (insert or existing).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    samples_json = json.dumps(sample_content_ids)
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO voice_eval_findings "
            "(extraction_prompt_label, failure_mode, severity, frequency, "
            "sample_content_ids, first_seen, last_seen) "
            "VALUES (?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT(extraction_prompt_label, failure_mode) DO UPDATE SET "
            "frequency = frequency + 1, "
            "severity = excluded.severity, "
            "sample_content_ids = excluded.sample_content_ids, "
            "last_seen = excluded.last_seen",
            (
                extraction_prompt_label,
                failure_mode,
                severity,
                samples_json,
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT finding_id FROM voice_eval_findings "
            "WHERE extraction_prompt_label = ? AND failure_mode = ?",
            (extraction_prompt_label, failure_mode),
        ).fetchone()
        return int(row["finding_id"])
