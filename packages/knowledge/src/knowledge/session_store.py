# src/knowledge/session_store.py
# SQLite store for voice session transcripts and user facts.

import json
import sqlite3

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.sessions_db

_CREATE_SESSIONS = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    started_at    TIMESTAMP NOT NULL,
    ended_at      TIMESTAMP,
    summary       TEXT
);
"""

_CREATE_TURNS = """
CREATE TABLE IF NOT EXISTS turns (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id),
    role          TEXT NOT NULL,
    content       TEXT NOT NULL,
    timestamp     TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);
"""

_CREATE_TOOL_CALLS = """
CREATE TABLE IF NOT EXISTS tool_calls (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    tool_name     TEXT NOT NULL,
    arguments     TEXT,
    result        TEXT,
    is_error      INTEGER NOT NULL DEFAULT 0,
    timestamp     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id);
"""

_CREATE_LLM_EVENTS = """
CREATE TABLE IF NOT EXISTS llm_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    model_label   TEXT NOT NULL,
    is_fallback   INTEGER NOT NULL DEFAULT 0,
    ttft_ms       REAL,
    total_ms      REAL,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    timestamp     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_llm_events_session ON llm_events(session_id);
"""

_CREATE_FACTS = """
CREATE TABLE IF NOT EXISTS facts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    subject       TEXT NOT NULL DEFAULT 'user',
    relation      TEXT NOT NULL,
    object        TEXT NOT NULL,
    weight        REAL NOT NULL DEFAULT 1.0,
    source        TEXT NOT NULL DEFAULT 'user',
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    valid_from    TEXT NOT NULL,
    valid_to      TEXT
);
CREATE INDEX IF NOT EXISTS idx_facts_relation ON facts(relation);
CREATE INDEX IF NOT EXISTS idx_facts_subject ON facts(subject);
CREATE INDEX IF NOT EXISTS idx_facts_last_used ON facts(last_used_at);
CREATE INDEX IF NOT EXISTS idx_facts_valid_to ON facts(valid_to);
CREATE UNIQUE INDEX IF NOT EXISTS uq_facts_current
    ON facts(subject, relation, object) WHERE valid_to IS NULL;
"""

_CREATE_FACTS_HISTORY = """
CREATE TABLE IF NOT EXISTS facts_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id       INTEGER,
    action        TEXT NOT NULL,
    old_subject   TEXT,
    old_relation  TEXT,
    old_object    TEXT,
    new_subject   TEXT,
    new_relation  TEXT,
    new_object    TEXT,
    changed_at    TEXT NOT NULL,
    changed_by    TEXT NOT NULL DEFAULT 'user'
);
CREATE INDEX IF NOT EXISTS idx_facts_history_fact ON facts_history(fact_id);
"""

_CREATE_PROFILE_ATTRS = """
CREATE TABLE IF NOT EXISTS profile_attrs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_subject      TEXT NOT NULL DEFAULT 'user',
    attribute         TEXT NOT NULL,
    value             TEXT NOT NULL,
    generated_at      TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    source_fact_ids   TEXT NOT NULL,
    valid_from        TIMESTAMP NOT NULL,
    valid_to          TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_profile_attrs_current
    ON profile_attrs(user_subject, attribute) WHERE valid_to IS NULL;
"""

_CREATE_LENS_LOG = """
CREATE TABLE IF NOT EXISTS lens_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    turn_index    INTEGER NOT NULL,
    lens          TEXT NOT NULL,
    chosen_by     TEXT NOT NULL,
    topic         TEXT,
    timestamp     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lens_log_session ON lens_log(session_id);
CREATE INDEX IF NOT EXISTS idx_lens_log_lens ON lens_log(lens);
"""

_CREATE_POLICY_LOG = """
CREATE TABLE IF NOT EXISTS policy_log (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    turn_index         INTEGER NOT NULL,
    intent             TEXT NOT NULL,
    opening_angle      TEXT NOT NULL,
    hook_anchor        TEXT,
    next_move_type     TEXT NOT NULL,
    topic_content_id   TEXT,
    profile_attr_count INTEGER NOT NULL,
    timestamp          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_policy_log_session ON policy_log(session_id);
CREATE INDEX IF NOT EXISTS idx_policy_log_intent ON policy_log(intent);
"""

_MIGRATE_SESSIONS_V2 = [
    "ALTER TABLE sessions ADD COLUMN prompt_n_docstrings_hash TEXT",
    "ALTER TABLE sessions ADD COLUMN model_config_hash TEXT",
]


# Column documentation lives in `field(metadata={"description": ...})`.
# Access programmatically via `dataclasses.fields(SessionRow)[i].metadata["description"]`.


@dataclass
class SessionRow:
    """One row from the `sessions` table — voice session lifecycle record."""

    session_id: str = field(
        metadata={"description": "Room name from LiveKit. Primary key."}
    )
    started_at: datetime = field(
        metadata={"description": "ISO 8601 UTC. Set on session creation."}
    )
    ended_at: datetime | None = field(
        metadata={"description": "Set on `end_session()`; None while session is live."}
    )
    summary: str | None = field(
        metadata={
            "description": (
                "Generated post-session by `agent/memory/summarize.py` "
                "subprocess; ~80–150 word natural-language summary."
            )
        }
    )
    prompt_n_docstrings_hash: str | None = field(
        default=None,
        metadata={
            "description": (
                "SHA256[:16] of main_agent.md + tool docstrings; pinned at "
                "session start so older sessions can be compared against the "
                "prompt-config that produced them."
            )
        },
    )
    model_config_hash: str | None = field(
        default=None,
        metadata={
            "description": (
                "Primary LLM provider/model label, e.g. 'openai/gpt-4.1-mini'."
            )
        },
    )


@dataclass
class TurnRow:
    """One row from the `turns` table — a single user/assistant message in a session."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(metadata={"description": "References sessions.session_id."})
    role: str = field(
        metadata={"description": "'user' or 'assistant' (LiveKit convention)."}
    )
    content: str = field(
        metadata={
            "description": "The message text — STT output for user, TTS input for assistant."
        }
    )
    timestamp: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the turn was appended."}
    )


@dataclass
class ToolCallRow:
    """One row from the `tool_calls` table — a single LLM-issued tool call within a session."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(
        metadata={"description": "References sessions.session_id (cascade delete)."}
    )
    tool_name: str = field(
        metadata={"description": "Function-tool name, e.g. 'fetch_subscription_item'."}
    )
    arguments: str | None = field(
        metadata={
            "description": "JSON-serialised call arguments; nullable for argless tools."
        }
    )
    result: str | None = field(
        metadata={
            "description": "Stringified return value or error message; truncated if huge."
        }
    )
    is_error: bool = field(
        metadata={
            "description": "True if the tool raised; False if it returned cleanly."
        }
    )
    timestamp: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the tool call completed."}
    )


@dataclass
class LLMEventRow:
    """One row from the `llm_events` table — per-LLM-call metrics for fallback detection + cost tracking."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(
        metadata={"description": "References sessions.session_id (cascade delete)."}
    )
    model_label: str = field(
        metadata={"description": "Provider/model label, e.g. 'openai/gpt-4.1-mini'."}
    )
    is_fallback: bool = field(
        metadata={
            "description": "True if this call hit the fallback chain (primary unavailable/timed out)."
        }
    )
    ttft_ms: float | None = field(
        metadata={
            "description": "Time-to-first-token in ms; nullable when not measured."
        }
    )
    total_ms: float | None = field(
        metadata={"description": "End-to-end LLM call latency in ms."}
    )
    input_tokens: int | None = field(
        metadata={"description": "Prompt token count reported by the provider."}
    )
    output_tokens: int | None = field(
        metadata={"description": "Completion token count reported by the provider."}
    )
    timestamp: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the LLM call started."}
    )


@dataclass
class FactRow:
    """One row from the `facts` table — a single profile triplet `(subject, relation, object)`.

    Phase 1: only currently-valid rows queried (`valid_to IS NULL`). Temporal columns
    are populated on insert but never used for filtering. Phase 1.5+ may flip to
    SCD-2 semantics — see spec §5.1.
    """

    id: int = field(metadata={"description": "Auto-increment primary key."})
    subject: str = field(
        metadata={
            "description": "Triplet subject. 'user' for Phase 1; reserved for future entities."
        }
    )
    relation: str = field(
        metadata={
            "description": (
                "Triplet relation type — canonical list in config/relations.yaml. "
                "Phase 1: role | project | expertise | curiosity | preference."
            )
        }
    )
    object: str = field(
        metadata={
            "description": "Triplet object — the human-readable fact text shown in the drawer."
        }
    )
    weight: float = field(
        metadata={
            "description": (
                "Phase 1: always 1.0. Phase 2: rule/LLM-derived facts get weight < 1.0 "
                "for ranking signal."
            )
        }
    )
    source: str = field(
        metadata={
            "description": "Provenance: 'user' | 'migrated' | (future) 'llm-judge' | 'rule'."
        }
    )
    created_at: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the fact was first inserted."}
    )
    last_used_at: datetime | None = field(
        metadata={
            "description": (
                "ISO 8601 UTC; touched whenever this fact is injected into a turn. "
                "Drives recency ranking for top-K selection."
            )
        }
    )
    valid_from: datetime = field(
        metadata={
            "description": (
                "ISO 8601 UTC; SCD-2 validity start. Phase 1: equals created_at."
            )
        }
    )
    valid_to: datetime | None = field(
        metadata={
            "description": (
                "ISO 8601 UTC; NULL = currently valid. Phase 1: always NULL "
                "(mutate-in-place semantics). Phase 1.5+ may set on supersede."
            )
        }
    )


@dataclass
class FactHistoryRow:
    """One row from the `facts_history` table — append-only audit log of every facts mutation."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    fact_id: int | None = field(
        metadata={
            "description": (
                "References the affected facts.id. Preserved on remove (the row in "
                "`facts` is gone but the id is still recorded here)."
            )
        }
    )
    action: str = field(
        metadata={"description": "Mutation kind: 'add' | 'update' | 'remove'."}
    )
    old_subject: str | None = field(
        metadata={"description": "Pre-change subject for update/remove; NULL for add."}
    )
    old_relation: str | None = field(
        metadata={"description": "Pre-change relation for update/remove; NULL for add."}
    )
    old_object: str | None = field(
        metadata={"description": "Pre-change object for update/remove; NULL for add."}
    )
    new_subject: str | None = field(
        metadata={"description": "Post-change subject for add/update; NULL for remove."}
    )
    new_relation: str | None = field(
        metadata={
            "description": "Post-change relation for add/update; NULL for remove."
        }
    )
    new_object: str | None = field(
        metadata={"description": "Post-change object for add/update; NULL for remove."}
    )
    changed_at: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the mutation was applied."}
    )
    changed_by: str = field(
        metadata={
            "description": (
                "Attribution: 'user' (voice/UI), or future 'llm-judge' / 'rule' "
                "for Phase 2."
            )
        }
    )


@dataclass
class LensLogRow:
    """One row from the `lens_log` table — episodic record of every lens activation."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(
        metadata={"description": "References sessions.session_id (cascade delete)."}
    )
    turn_index: int = field(
        metadata={
            "description": "Monotonic per-session turn counter (incremented even on bypass/error)."
        }
    )
    lens: str = field(
        metadata={
            "description": (
                "Which lens fired: applicability | explore | critical | connection | teaching."
            )
        }
    )
    chosen_by: str = field(
        metadata={
            "description": (
                "How the lens was selected: 'override' (trigger phrase), "
                "'inferred' (topic-fact match), or 'default' (fallback)."
            )
        }
    )
    topic: str | None = field(
        metadata={
            "description": (
                "Optional topic label for inference path. Phase 1: always NULL "
                "(naive topic extraction not yet wired)."
            )
        }
    )
    timestamp: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the lens was activated."}
    )


@dataclass
class PolicyLogRow:
    """One row from the `policy_log` table — per-turn response-policy
    selection. Parallel to `lens_log` while both selectors run; joining
    on `(session_id, turn_index)` gives a side-by-side comparison that
    drives the eventual lens-demotion decision (plan §Roadmap 5)."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(
        metadata={"description": "References sessions.session_id (cascade delete)."}
    )
    turn_index: int = field(
        metadata={
            "description": (
                "Monotonic per-session turn counter. Same value as the "
                "matching `lens_log.turn_index` — join the two tables on "
                "(session_id, turn_index) for side-by-side comparison."
            )
        }
    )
    intent: str = field(
        metadata={
            "description": (
                "Classifier output: mechanism | applicability | focus | "
                "comparison | critique | connection. Vocab-drift / "
                "hallucination falls back to 'mechanism' (safest default)."
            )
        }
    )
    opening_angle: str = field(
        metadata={
            "description": (
                "The angle the agent was told to take this turn, derived "
                "from `intent` via a pure mapping: "
                "apply | reduce | explain | compare | critique | tie_back."
            )
        }
    )
    hook_anchor: str | None = field(
        metadata={
            "description": (
                "Topic Card attribute value the policy pinned the answer "
                "to — e.g. the `transferable_pattern` for an applicability "
                "turn, or the first `candidate_tie_backs` entry for a "
                "connection turn. NULL when no Topic Card is active or "
                "the rule's source attribute is missing."
            )
        }
    )
    next_move_type: str = field(
        metadata={
            "description": (
                "Follow-up move the agent was steered toward: "
                "guided_reading | paraphrase_check | drill_down | tie_back. "
                "Records intent, not outcome — useful for retroactively "
                "scoring whether the user-felt experience matched."
            )
        }
    )
    topic_content_id: str | None = field(
        metadata={
            "description": (
                "Active content's `content_id` at policy-selection time "
                "(from the session-keyed registry in `tools/_common.py`). "
                "NULL when no content is in scope — e.g. first turn "
                "before any fetch, or sessions that never open an item."
            )
        }
    )
    profile_attr_count: int = field(
        metadata={
            "description": (
                "Number of currently-valid `profile_attrs` rows when the "
                "policy fired. 0 = canonical Profile Card empty (agent "
                "still on the Phase 1 raw-facts fallback). Climbing away "
                "from 0 is the coverage signal as users accumulate "
                "canonical profiles."
            )
        }
    )
    timestamp: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the policy was selected."}
    )


_initialised: set[Path] = set()


@contextmanager
def _connect(db_path: Path = DB_PATH):  # type: ignore[return]
    """Open a fresh per-call connection, yield it inside a transaction, then close.

    Using a new connection per call eliminates all shared-mutable-state races
    when multiple threads (NiceGUI run.io_bound / ThreadPoolExecutor) call store
    functions concurrently.  WAL mode means concurrent readers never block each
    other, and SQLite serialises writers at the file level.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    if db_path not in _initialised:
        conn.executescript(
            _CREATE_SESSIONS
            + _CREATE_TURNS
            + _CREATE_TOOL_CALLS
            + _CREATE_LLM_EVENTS
            + _CREATE_FACTS
            + _CREATE_FACTS_HISTORY
            + _CREATE_PROFILE_ATTRS
            + _CREATE_LENS_LOG
            + _CREATE_POLICY_LOG
        )
        # Additive column migrations (idempotent)
        for stmt in _MIGRATE_SESSIONS_V2:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass  # column already exists
        conn.commit()
        _initialised.add(db_path)
    try:
        with conn:  # commits on success, rolls back on exception
            yield conn
    finally:
        conn.close()


def create_session(
    session_id: str,
    *,
    prompt_n_docstrings_hash: str | None = None,
    model_config_hash: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Create a new session record."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions "
            "(session_id, started_at, prompt_n_docstrings_hash, model_config_hash) "
            "VALUES (?, ?, ?, ?)",
            (session_id, now, prompt_n_docstrings_hash, model_config_hash),
        )


def end_session(
    session_id: str, summary: str | None = None, db_path: Path = DB_PATH
) -> None:
    """Mark a session as ended and optionally store a summary.

    Safe to call multiple times: ended_at is only set on the first call,
    and summary is only written when provided (never overwrites with NULL).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE sessions SET
                ended_at = COALESCE(ended_at, ?),
                summary  = COALESCE(?, summary)
            WHERE session_id = ?
            """,
            (now, summary, session_id),
        )


def append_turn(
    session_id: str, role: str, content: str, db_path: Path = DB_PATH
) -> None:
    """Append a transcript turn to a session."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO turns (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now),
        )


def get_session(session_id: str, db_path: Path = DB_PATH) -> SessionRow | None:
    """Return a single session by ID, or None if not found."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    if row is None:
        return None
    return SessionRow(
        session_id=row["session_id"],
        started_at=datetime.fromisoformat(row["started_at"]),
        ended_at=datetime.fromisoformat(row["ended_at"]) if row["ended_at"] else None,
        summary=row["summary"],
        prompt_n_docstrings_hash=row["prompt_n_docstrings_hash"],
        model_config_hash=row["model_config_hash"],
    )


def get_session_turns(session_id: str, db_path: Path = DB_PATH) -> list[TurnRow]:
    """Return all turns for a session, ordered chronologically."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
    return [
        TurnRow(
            id=r["id"],
            session_id=r["session_id"],
            role=r["role"],
            content=r["content"],
            timestamp=datetime.fromisoformat(r["timestamp"]),
        )
        for r in rows
    ]


def get_recent_sessions(limit: int = 10, db_path: Path = DB_PATH) -> list[SessionRow]:
    """Return the most recent sessions, newest first.

    Includes sessions without ended_at (orphaned due to crash) so they
    remain visible and deletable instead of becoming permanently hidden.
    """
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM sessions ORDER BY started_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        SessionRow(
            session_id=r["session_id"],
            started_at=datetime.fromisoformat(r["started_at"]),
            ended_at=datetime.fromisoformat(r["ended_at"]) if r["ended_at"] else None,
            summary=r["summary"],
            prompt_n_docstrings_hash=r["prompt_n_docstrings_hash"],
            model_config_hash=r["model_config_hash"],
        )
        for r in rows
    ]


def get_last_session_summary(db_path: Path = DB_PATH) -> str | None:
    """Return the summary of the most recent ended session, or None."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT summary FROM sessions WHERE ended_at IS NOT NULL "
            "ORDER BY ended_at DESC LIMIT 1",
        ).fetchone()
    if row is None or row["summary"] is None:
        return None
    return row["summary"]


def delete_session(session_id: str, db_path: Path = DB_PATH) -> None:
    """Delete a session and all related data (turns, tool_calls, llm_events).

    The turns table predates ON DELETE CASCADE, so we delete explicitly.
    tool_calls and llm_events cascade automatically.
    """
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


# ── Tool calls ───────────────────────────────────────────────────────────────


def append_tool_call(
    session_id: str,
    tool_name: str,
    arguments: str | None = None,
    result: str | None = None,
    is_error: bool = False,
    db_path: Path = DB_PATH,
) -> None:
    """Record a tool call made during a session."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO tool_calls "
            "(session_id, tool_name, arguments, result, is_error, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, tool_name, arguments, result, int(is_error), now),
        )


def get_tool_calls(session_id: str, db_path: Path = DB_PATH) -> list[ToolCallRow]:
    """Return all tool calls for a session, ordered chronologically."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM tool_calls WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
    return [
        ToolCallRow(
            id=r["id"],
            session_id=r["session_id"],
            tool_name=r["tool_name"],
            arguments=r["arguments"],
            result=r["result"],
            is_error=bool(r["is_error"]),
            timestamp=datetime.fromisoformat(r["timestamp"]),
        )
        for r in rows
    ]


# ── LLM events ──────────────────────────────────────────────────────────────


def append_llm_event(
    session_id: str,
    model_label: str,
    is_fallback: bool = False,
    ttft_ms: float | None = None,
    total_ms: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Record an LLM call event during a session."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO llm_events "
            "(session_id, model_label, is_fallback, ttft_ms, total_ms, "
            "input_tokens, output_tokens, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                model_label,
                int(is_fallback),
                ttft_ms,
                total_ms,
                input_tokens,
                output_tokens,
                now,
            ),
        )


def get_llm_events(session_id: str, db_path: Path = DB_PATH) -> list[LLMEventRow]:
    """Return all LLM events for a session, ordered chronologically."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM llm_events WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
    return [
        LLMEventRow(
            id=r["id"],
            session_id=r["session_id"],
            model_label=r["model_label"],
            is_fallback=bool(r["is_fallback"]),
            ttft_ms=r["ttft_ms"],
            total_ms=r["total_ms"],
            input_tokens=r["input_tokens"],
            output_tokens=r["output_tokens"],
            timestamp=datetime.fromisoformat(r["timestamp"]),
        )
        for r in rows
    ]


# ── Lens log ────────────────────────────────────────────────────────────────


def append_lens_log(
    session_id: str,
    *,
    turn_index: int,
    lens: str,
    chosen_by: str,
    topic: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Record a lens activation event.

    Write-only in Phase 1. Phase 2 reads this table for promotion-rule
    pattern mining.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO lens_log
              (session_id, turn_index, lens, chosen_by, topic, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, turn_index, lens, chosen_by, topic, now),
        )


# ── Policy log ───────────────────────────────────────────────────────────────


def append_policy_log(
    session_id: str,
    *,
    turn_index: int,
    intent: str,
    opening_angle: str,
    hook_anchor: str | None,
    next_move_type: str,
    topic_content_id: str | None,
    profile_attr_count: int,
    db_path: Path = DB_PATH,
) -> None:
    """Record a per-turn response-policy selection.

    Write-only audit log. Parallel to `lens_log` while the response-policy
    path is under evaluation; the comparison drives the eventual lens
    demotion (Roadmap 5 in the plan).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO policy_log
              (session_id, turn_index, intent, opening_angle, hook_anchor,
               next_move_type, topic_content_id, profile_attr_count, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                turn_index,
                intent,
                opening_angle,
                hook_anchor,
                next_move_type,
                topic_content_id,
                profile_attr_count,
                now,
            ),
        )


# ── Facts CRUD with history audit hooks ─────────────────────────────────────


def _schedule_profile_regen(db_path: Path) -> None:
    """Fire-and-forget trigger for canonical Profile Card regeneration.

    Lazy-imports `knowledge.profile_processor` to avoid a module-load cycle
    (profile_processor itself imports session_store). The dispatch lives
    in the data layer so every caller (voice agent, frontend, MCP, scripts)
    fires the same hook automatically.
    """
    from knowledge import profile_processor

    profile_processor.schedule_regeneration(db_path)


def _row_to_fact(r: sqlite3.Row) -> FactRow:
    return FactRow(
        id=r["id"],
        subject=r["subject"],
        relation=r["relation"],
        object=r["object"],
        weight=r["weight"],
        source=r["source"],
        created_at=datetime.fromisoformat(r["created_at"]),
        last_used_at=(
            datetime.fromisoformat(r["last_used_at"]) if r["last_used_at"] else None
        ),
        valid_from=datetime.fromisoformat(r["valid_from"]),
        valid_to=datetime.fromisoformat(r["valid_to"]) if r["valid_to"] else None,
    )


def add_fact(
    relation: str,
    object: str,
    *,
    subject: str = "user",
    source: str = "user",
    weight: float = 1.0,
    db_path: Path = DB_PATH,
) -> int:
    """Add a fact triplet. Returns the new fact_id.

    Idempotent: if an identical (subject, relation, object) already exists with
    valid_to IS NULL (i.e. currently valid), returns its existing id without
    inserting (matches the partial unique index uq_facts_current).

    Atomically appends an `add` row to `facts_history`.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM facts WHERE subject = ? AND relation = ? AND object = ? "
            "AND valid_to IS NULL",
            (subject, relation, object),
        ).fetchone()
        if existing is not None:
            return int(existing["id"])

        cursor = conn.execute(
            "INSERT INTO facts "
            "(subject, relation, object, weight, source, created_at, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (subject, relation, object, weight, source, now, now),
        )
        fact_id = int(cursor.lastrowid or 0)
        conn.execute(
            "INSERT INTO facts_history "
            "(fact_id, action, new_subject, new_relation, new_object, changed_at) "
            "VALUES (?, 'add', ?, ?, ?, ?)",
            (fact_id, subject, relation, object, now),
        )
    _schedule_profile_regen(db_path)
    return fact_id


def list_facts(
    *,
    relations: list[str] | None = None,
    subject: str = "user",
    db_path: Path = DB_PATH,
) -> list[FactRow]:
    """Return facts for the given subject, optionally filtered by relation types.

    In Phase 1, only currently-valid facts are returned (`valid_to IS NULL`).
    """
    sql = "SELECT * FROM facts WHERE subject = ? AND valid_to IS NULL"
    params: list[object] = [subject]
    if relations:
        placeholders = ",".join("?" for _ in relations)
        sql += f" AND relation IN ({placeholders})"
        params.extend(relations)
    sql += " ORDER BY id"
    with _connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_fact(r) for r in rows]


def get_facts_by_ids(ids: list[int], *, db_path: Path = DB_PATH) -> list[FactRow]:
    """Look up facts by id list. Returns rows in the order ids were given.
    Missing ids are silently skipped."""
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM facts WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    by_id = {r["id"]: _row_to_fact(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def update_fact(
    fact_id: int,
    *,
    relation: str | None = None,
    object: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Update relation and/or object of an existing fact.

    Phase 1 semantics: mutate in place. (Future Zep-style semantics would set
    old row's valid_to and INSERT a new row — see spec §5.1.)

    Atomically appends an `update` row to `facts_history`.

    Raises ValueError if fact_id not found, regardless of whether the call
    would actually change anything (no silent miss).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        existing = conn.execute(
            "SELECT subject, relation, object FROM facts WHERE id = ?",
            (fact_id,),
        ).fetchone()
        if existing is None:
            raise ValueError(f"Fact {fact_id} not found")
        if relation is None and object is None:
            return  # nothing to change; existence already verified

        new_relation = relation if relation is not None else existing["relation"]
        new_object = object if object is not None else existing["object"]
        conn.execute(
            "UPDATE facts SET relation = ?, object = ? WHERE id = ?",
            (new_relation, new_object, fact_id),
        )
        conn.execute(
            "INSERT INTO facts_history "
            "(fact_id, action, old_subject, old_relation, old_object, "
            "new_subject, new_relation, new_object, changed_at) "
            "VALUES (?, 'update', ?, ?, ?, ?, ?, ?, ?)",
            (
                fact_id,
                existing["subject"],
                existing["relation"],
                existing["object"],
                existing["subject"],
                new_relation,
                new_object,
                now,
            ),
        )
    _schedule_profile_regen(db_path)


def remove_fact(fact_id: int, *, db_path: Path = DB_PATH) -> None:
    """Hard-delete a fact. Phase 1 semantics.

    Silent no-op if the fact_id doesn't exist.

    Atomically appends a `remove` row to `facts_history` (with fact_id
    preserved so history references the deleted id).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        existing = conn.execute(
            "SELECT subject, relation, object FROM facts WHERE id = ?",
            (fact_id,),
        ).fetchone()
        if existing is None:
            return
        conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
        conn.execute(
            "INSERT INTO facts_history "
            "(fact_id, action, old_subject, old_relation, old_object, changed_at) "
            "VALUES (?, 'remove', ?, ?, ?, ?)",
            (
                fact_id,
                existing["subject"],
                existing["relation"],
                existing["object"],
                now,
            ),
        )
    _schedule_profile_regen(db_path)


def touch_fact(fact_id: int, *, db_path: Path = DB_PATH) -> None:
    """Update last_used_at to now. Called when a fact is injected into context.

    Silent no-op if fact_id doesn't exist. Intentionally does NOT append a
    `facts_history` row — touches are recency hints, not audited mutations."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM facts WHERE id = ?", (fact_id,)
        ).fetchone()
        if existing is None:
            return
        conn.execute(
            "UPDATE facts SET last_used_at = ? WHERE id = ?",
            (now, fact_id),
        )


# ── Canonical Profile Card (profile_attrs) ──────────────────────────────────


def get_profile_card(
    *, user_subject: str = "user", db_path: Path = DB_PATH
) -> dict[str, str]:
    """Return the currently-valid Profile Card as {attribute: value}.

    Reads only rows where valid_to IS NULL — the partial unique index
    `idx_profile_attrs_current` guarantees at most one current row per
    (user_subject, attribute).
    """
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT attribute, value FROM profile_attrs "
            "WHERE user_subject = ? AND valid_to IS NULL",
            (user_subject,),
        ).fetchall()
    return {r["attribute"]: r["value"] for r in rows}


def is_profile_stale(*, user_subject: str = "user", db_path: Path = DB_PATH) -> bool:
    """True if facts have changed since the last Profile Card regeneration.

    Cheap predicate (two MAX queries, no LLM) used at agent session start
    to gate `profile_processor.schedule_regeneration`. Required because the
    frontend container has no LLM stack — its fact-write daemon-thread
    regen silently fails, and the agent picks up the slack at next session.

    Returns True when: facts exist AND (profile_attrs empty OR newest fact
    created after newest profile_attrs row). Returns False when no facts
    exist at all (nothing to regenerate against).
    """
    with _connect(db_path) as conn:
        facts_max = conn.execute(
            "SELECT MAX(created_at) FROM facts "
            "WHERE subject = ? AND valid_to IS NULL",
            (user_subject,),
        ).fetchone()[0]
        attrs_max = conn.execute(
            "SELECT MAX(generated_at) FROM profile_attrs "
            "WHERE user_subject = ? AND valid_to IS NULL",
            (user_subject,),
        ).fetchone()[0]
    if facts_max is None:
        return False
    if attrs_max is None:
        return True
    # Strict >: timestamps are second-precision ISO strings, so a write and
    # a regen landing in the same second compare equal → not stale. Real
    # frontend-write staleness is minutes-to-days, so the tie window never
    # matters in practice.
    return facts_max > attrs_max


def apply_profile_diff(
    new_card: dict[str, str],
    *,
    source_fact_ids: list[int],
    generator_version: str,
    user_subject: str = "user",
    db_path: Path = DB_PATH,
) -> None:
    """Apply a regenerated Profile Card via diff-and-close semantics.

    For each attribute in `new_card`: if value differs from currently-valid
    row → close the old row (valid_to = now), insert new row. If unchanged
    → no-op (idempotent regen, no false history churn). For each
    currently-valid attribute *not* in `new_card`: close it out.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    source_fact_ids_json = json.dumps(source_fact_ids)
    with _connect(db_path) as conn:
        current_rows = conn.execute(
            "SELECT id, attribute, value FROM profile_attrs "
            "WHERE user_subject = ? AND valid_to IS NULL",
            (user_subject,),
        ).fetchall()
        current = {r["attribute"]: (r["id"], r["value"]) for r in current_rows}

        for attribute, value in new_card.items():
            if attribute in current:
                old_id, old_value = current[attribute]
                if old_value == value:
                    continue  # unchanged → no-op
                conn.execute(
                    "UPDATE profile_attrs SET valid_to = ? WHERE id = ?",
                    (now, old_id),
                )
            # OR IGNORE so a concurrent regen losing the race against the
            # partial unique index `idx_profile_attrs_current` no-ops
            # instead of raising IntegrityError (winner's row stays
            # canonical; loser's hypothesis discarded).
            conn.execute(
                "INSERT OR IGNORE INTO profile_attrs "
                "(user_subject, attribute, value, generated_at, "
                "generator_version, source_fact_ids, valid_from) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    user_subject,
                    attribute,
                    value,
                    now,
                    generator_version,
                    source_fact_ids_json,
                    now,
                ),
            )

        for attribute, (old_id, _) in current.items():
            if attribute not in new_card:
                conn.execute(
                    "UPDATE profile_attrs SET valid_to = ? WHERE id = ?",
                    (now, old_id),
                )
