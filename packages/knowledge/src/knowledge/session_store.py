import json
import re
import sqlite3
import threading

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from knowledge._db import DB_PATH
from knowledge._db import _connect as _open_connection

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
    timestamp     TIMESTAMP NOT NULL,
    tool_call_id  TEXT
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

_CREATE_EVENTS = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    seq           INTEGER NOT NULL,
    timestamp     TEXT NOT NULL,
    type          TEXT NOT NULL,
    content       TEXT,
    tool_call_ref INTEGER REFERENCES tool_calls(id),
    group_id      TEXT,
    agent         TEXT,
    UNIQUE(session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);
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

# FROZEN AS OF v0.31.0 — production lens injection (`inject_lens_for_turn`
# and the lens picker) was deleted; no new rows are written here. CREATE
# statement kept so historical rows in existing DBs remain queryable and
# fresh DBs created via migration still get the table.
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
    topic_prompt_label TEXT,
    timestamp          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_policy_log_session ON policy_log(session_id);
CREATE INDEX IF NOT EXISTS idx_policy_log_intent ON policy_log(intent);
"""

_CREATE_CORE_LLM_CALLS = """
CREATE TABLE IF NOT EXISTS core_llm_calls (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    caller_name     TEXT NOT NULL,
    instruction     TEXT,
    content         TEXT NOT NULL,
    output          TEXT NOT NULL,
    schema_name     TEXT,
    prompt_label    TEXT,
    model_label     TEXT NOT NULL,
    is_fallback     INTEGER NOT NULL DEFAULT 0,
    duration_ms     REAL,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    cached_tokens   INTEGER,
    generation_hash TEXT,
    timestamp       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_core_llm_calls_session ON core_llm_calls(session_id);
CREATE INDEX IF NOT EXISTS idx_core_llm_calls_session_caller
    ON core_llm_calls(session_id, caller_name);
"""

_MIGRATE_SESSIONS_V2 = [
    "ALTER TABLE sessions ADD COLUMN prompt_n_docstrings_hash TEXT",
    "ALTER TABLE sessions ADD COLUMN model_config_hash TEXT",
]

_MIGRATE_PROMPT_LABEL_V3 = [
    "ALTER TABLE sessions ADD COLUMN main_agent_prompt_label TEXT",
    "ALTER TABLE llm_events ADD COLUMN prompt_label TEXT",
]

# MANUAL ONE-OFF — NOT applied automatically. Listed here as the canonical
# DDL for the prod migration; run by hand against the prod sessions.db once
# per environment (idempotent: re-runs raise `OperationalError: duplicate
# column name`, safe to ignore). Fresh DBs already get `topic_prompt_label`
# via `_CREATE_POLICY_LOG` above — only existing deployments need this.
#
# Why manual: idempotent reconcile scripts shouldn't carry one-time data-
# layer migrations (see feedback memory: "Keep one-time migration commands
# out of idempotent reconcile scripts"). Apply via:
#   sqlite3 data/sessions.db "ALTER TABLE policy_log ADD COLUMN topic_prompt_label TEXT"
_MIGRATE_POLICY_LOG_V2 = [
    "ALTER TABLE policy_log ADD COLUMN topic_prompt_label TEXT",
]

_MIGRATE_TURNS_V2 = [
    "ALTER TABLE turns ADD COLUMN tool_call_id TEXT",
    "CREATE INDEX IF NOT EXISTS idx_turns_tool_call_id "
    "ON turns(tool_call_id) WHERE tool_call_id IS NOT NULL",
]

# Enriches tool_calls so consumers stop parsing result-text blobs:
#   provider_call_id   — the OpenAI/provider call id (the old turns.tool_call_id),
#                        pairs an assistant tool-call with its tool-result. A DB
#                        identity distinct from events.tool_call_ref (the FK).
#   content_id         — the canonical {source_key}::{identity}, promoted out of
#                        the [content_id: …] result marker into a column.
#   quality_flag       — full | truncated | partial | error | unknown.
#   triggering_event_id — events(id) of the tool_call event that issued this call.
_MIGRATE_TOOL_CALLS_V2 = [
    "ALTER TABLE tool_calls ADD COLUMN provider_call_id TEXT",
    "ALTER TABLE tool_calls ADD COLUMN content_id TEXT",
    "ALTER TABLE tool_calls ADD COLUMN quality_flag TEXT",
    "ALTER TABLE tool_calls ADD COLUMN triggering_event_id INTEGER",
    "CREATE INDEX IF NOT EXISTS idx_tool_calls_content_id "
    "ON tool_calls(content_id) WHERE content_id IS NOT NULL",
]

# Attributes an events row to the subagent that produced it (e.g. 'coach'
# for the apply-coaching AgentTask); NULL = the main agent. Coach turns are
# otherwise indistinguishable from main-agent turns in replay/forensics.
_MIGRATE_EVENTS_V2 = [
    "ALTER TABLE events ADD COLUMN agent TEXT",
]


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
    main_agent_prompt_label: str | None = field(
        default=None,
        metadata={
            "description": (
                "Active label for `core.prompts.main_agent/<label>.md` at "
                "session start (e.g. 'v1'). Captured per-session as the cheap "
                "aggregate; per-turn detail lives in llm_events.prompt_label."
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
    tool_call_id: str | None = field(
        default=None,
        metadata={
            "description": (
                "OpenAI-emitted call id linking role='tool_call' and role='tool' rows. "
                "NULL on user/assistant rows and on tool roundtrips written pre-_MIGRATE_TURNS_V2."
            )
        },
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
    prompt_label: str | None = field(
        default=None,
        metadata={
            "description": (
                "Active main-agent prompt label (e.g. 'v1') when this call ran. "
                "NULL for sub-agent calls dispatched via `core.llm` since they "
                "use their own prompt families."
            )
        },
    )


@dataclass
class PolicyLogRow:
    """One row from the `policy_log` table — per-turn response-policy
    selection. Frozen as of v0.30.0 (no new writes from production);
    historical rows replayed by `packages/eval/src/eval/replay/`."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(
        metadata={"description": "References sessions.session_id (cascade delete)."}
    )
    turn_index: int = field(
        metadata={"description": "Monotonic per-session turn counter."}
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


@dataclass
class CoreLLMCallRow:
    """One row from the `core_llm_calls` table — full input/output payload
    for a `core.llm.call` / `call_structured` invocation. Persisted via the
    chokepoint in `core.llm.invoke._emit_telemetry` so every caller routed
    through `core.llm` (`extract_content`, `ask_about_content`,
    `profile_processor`, `summarize`, MCP extraction-cache) lands the same
    shape. Lets the replay substrate reconstruct historical calls without
    cross-DB joins or wrapper-regex parsing."""

    id: int = field(metadata={"description": "Auto-increment primary key."})
    session_id: str = field(
        metadata={"description": "References sessions.session_id (cascade delete)."}
    )
    caller_name: str = field(
        metadata={
            "description": (
                "Logical caller, e.g. 'extract_content', 'ask_about_content', "
                "'profile_processor', 'summarize'. Drives `llm:<caller>` SPAN "
                "name in Langfuse and lets replay filter to one caller per query."
            )
        }
    )
    instruction: str | None = field(
        metadata={
            "description": (
                "Instruction string sent to the LLM as the trailing HumanMessage. "
                "NULL on backfilled rows — reconstructing from current code would "
                "falsify the field if the prompt body has drifted since the call."
            )
        }
    )
    content: str = field(
        metadata={
            "description": (
                "Content payload sent to the LLM. For extraction/ask "
                "callers this is the article body — duplicates "
                "`raw_store.contents.content_md` but persisting it here "
                "keeps replay reads single-table."
            )
        }
    )
    output: str = field(
        metadata={"description": "LLMCallResult.text — the model's textual response."}
    )
    schema_name: str | None = field(
        metadata={
            "description": (
                "pydantic schema name for `call_structured` (e.g. 'ProfileCard'). "
                "NULL for plain `call()` invocations."
            )
        }
    )
    prompt_label: str | None = field(
        metadata={
            "description": (
                "Active prompt-family label at call time (e.g. 'v4' for "
                "extraction). Forward-fed via `extra_observation_metadata` "
                "or inferred from `core.config.settings`."
            )
        }
    )
    model_label: str | None = field(
        metadata={
            "description": (
                "Provider/model label of the backend that actually answered "
                "(e.g. 'openai/gpt-4.1-mini'). Matches `llm_events.model_label`."
            )
        }
    )
    is_fallback: bool = field(
        metadata={"description": "True when a non-primary backend answered."}
    )
    duration_ms: float | None = field(
        metadata={"description": "Wall time for the call in milliseconds."}
    )
    input_tokens: int | None = field(
        metadata={"description": "Provider-reported prompt tokens."}
    )
    output_tokens: int | None = field(
        metadata={"description": "Provider-reported completion tokens."}
    )
    cached_tokens: int | None = field(
        metadata={
            "description": (
                "`usage_metadata.input_token_details.cache_read` — prefix-cache "
                "hits (OpenAI implicit, Anthropic cache_control). Replay can "
                "audit warm-vs-cold per caller."
            )
        }
    )
    generation_hash: str | None = field(
        metadata={
            "description": (
                "SHA256[:16] of `instruction + content` at call time. Stable "
                "identifier for 'were these two calls actually identical "
                "prompts?' — labels like 'v4' can move silently when a prompt "
                "file is edited; the hash does not. NULL on backfilled rows "
                "(original prompt body not recoverable from current code)."
            )
        }
    )
    timestamp: datetime = field(
        metadata={"description": "ISO 8601 UTC; when the call completed."}
    )


_CONTENT_ID_MARKER = re.compile(r"\[content_id:\s*([^\]]+)\]")


def classify_quality(result: str | None, *, is_error: bool) -> str:
    """Map a tool result to a `quality_flag` (full|truncated|error|unknown).

    A raising tool wins as `error`; a missing result is `unknown`; the
    fetcher's "Partial Article Only" sentinel means a length-capped fetch
    (`truncated`); anything else that returned text is `full`.
    """
    if is_error:
        return "error"
    if result is None:
        return "unknown"
    if "Partial Article Only" in result:
        return "truncated"
    return "full"


def extract_content_id(arguments: str | None, result: str | None) -> str | None:
    """Resolve the canonical `{source_key}::{identity}` for a tool call.

    Prefers the structured `arguments` JSON (a fetch tool's `source_key` + `url`
    assemble to the same string the agent stamps as the content_id, or an
    explicit `content_ids` list), falling back to the `[content_id: …]` marker
    the fetcher writes into the result. Returns None for tools with no content.
    """
    if arguments:
        try:
            data = json.loads(arguments)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            source_key = data.get("source_key")
            url = data.get("url")
            if (
                isinstance(source_key, str)
                and isinstance(url, str)
                and source_key
                and url
            ):
                return f"{source_key}::{url}"
            ids = data.get("content_ids")
            if isinstance(ids, list) and ids and isinstance(ids[0], str):
                return ids[0]
            cid = data.get("content_id")  # ask_about_content takes a singular id
            if isinstance(cid, str) and cid:
                return cid
    if result:
        m = _CONTENT_ID_MARKER.search(result)
        if m:
            return m.group(1).strip()
    return None


_session_tables_initialised: set[Path] = set()
_session_init_lock = threading.Lock()


@contextmanager
def _connect(
    db_path: Path | None = None,
) -> Generator[sqlite3.Connection, None, None]:
    """Wrap `_db._connect` with per-DB-file session-side DDL initialisation.

    Tables managed here are session-audit only. The shared user-store DDL
    runs independently when `user_store._connect` is called against the
    same DB file.
    """
    path = db_path if db_path is not None else DB_PATH
    with _open_connection(path) as conn:
        # Hold the lock through DDL so concurrent first-callers from
        # run.io_bound's ThreadPoolExecutor don't race past the "already
        # initialised" check before the tables actually exist.
        with _session_init_lock:
            if path not in _session_tables_initialised:
                conn.executescript(
                    _CREATE_SESSIONS
                    + _CREATE_TURNS
                    + _CREATE_TOOL_CALLS
                    + _CREATE_EVENTS
                    + _CREATE_LLM_EVENTS
                    + _CREATE_LENS_LOG
                    + _CREATE_POLICY_LOG
                    + _CREATE_CORE_LLM_CALLS
                )
                for stmt in (
                    *_MIGRATE_SESSIONS_V2,
                    *_MIGRATE_PROMPT_LABEL_V3,
                    *_MIGRATE_TURNS_V2,
                    *_MIGRATE_TOOL_CALLS_V2,
                    *_MIGRATE_EVENTS_V2,
                ):
                    try:
                        conn.execute(stmt)
                    except sqlite3.OperationalError:
                        pass  # column already exists
                _session_tables_initialised.add(path)
        yield conn


def create_session(
    session_id: str,
    *,
    prompt_n_docstrings_hash: str | None = None,
    model_config_hash: str | None = None,
    main_agent_prompt_label: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Create a new session record."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions "
            "(session_id, started_at, prompt_n_docstrings_hash, "
            "model_config_hash, main_agent_prompt_label) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                session_id,
                now,
                prompt_n_docstrings_hash,
                model_config_hash,
                main_agent_prompt_label,
            ),
        )


def end_session(
    session_id: str, summary: str | None = None, db_path: Path | None = None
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
    session_id: str,
    role: str,
    content: str,
    db_path: Path | None = None,
    *,
    tool_call_id: str | None = None,
) -> int:
    """Append a transcript turn to a session; return the inserted row id."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO turns (session_id, role, content, timestamp, tool_call_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (session_id, role, content, now, tool_call_id),
        )
        return int(cur.lastrowid or 0)


def _next_seq(conn: sqlite3.Connection, session_id: str) -> int:
    """Next per-session monotonic event seq. Caller holds the write txn so the
    read-then-insert is atomic; `UNIQUE(session_id, seq)` is the backstop."""
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return int(row[0])


def append_event(
    session_id: str,
    *,
    type: str,
    content: str | None = None,
    tool_call_ref: int | None = None,
    agent: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Append one ordered event to a session; return the inserted event id.

    `type` ∈ {user_msg, assistant_msg, tool_call, tool_result, coach_handback}.
    `content` holds text for the *_msg types (None for tool_* types);
    `tool_call_ref` FKs into `tool_calls(id)` for tool_* types. `agent`
    attributes the row to a subagent (e.g. "coach"); None = main agent.
    `seq` is allocated monotonically here.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        seq = _next_seq(conn, session_id)
        cur = conn.execute(
            "INSERT INTO events "
            "(session_id, seq, timestamp, type, content, tool_call_ref, agent) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, seq, now, type, content, tool_call_ref, agent),
        )
        return int(cur.lastrowid or 0)


def record_message(
    session_id: str,
    role: str,
    content: str,
    agent: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Atomically record a user/assistant message as a legacy `turns` row + an
    ordered `events` row; return the event id.

    The live message path during the migration window — dual-writes `turns`
    (legacy readers) and `events` (`user_msg`/`assistant_msg`) in one
    transaction. `agent` attributes the events row to a subagent (e.g.
    "coach"); None = main agent (the `turns` row carries no attribution).
    Raises `sqlite3.IntegrityError` when the session row is gone
    (the agent's late-turn race guard depends on this, same as `append_turn`).
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO turns (session_id, role, content, timestamp) "
            "VALUES (?, ?, ?, ?)",
            (session_id, role, content, now),
        )
        cur = conn.execute(
            "INSERT INTO events (session_id, seq, timestamp, type, content, agent) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                session_id,
                _next_seq(conn, session_id),
                now,
                f"{role}_msg",
                content,
                agent,
            ),
        )
        return int(cur.lastrowid or 0)


def get_session(session_id: str, db_path: Path | None = None) -> SessionRow | None:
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
        main_agent_prompt_label=row["main_agent_prompt_label"],
    )


def get_session_turns(session_id: str, db_path: Path | None = None) -> list[TurnRow]:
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
            tool_call_id=r["tool_call_id"],
        )
        for r in rows
    ]


def get_recent_sessions(
    limit: int = 10,
    db_path: Path | None = None,
    *,
    before: datetime | None = None,
) -> list[SessionRow]:
    """Return the most recent sessions, newest first.

    Includes sessions without ended_at (orphaned due to crash) so they
    remain visible and deletable instead of becoming permanently hidden.

    `before` filters to sessions whose `started_at < before` — used by the
    replay substrate to reconstruct the "prior sessions" the agent saw at
    a historic session's start (without this, replay sees future sessions).
    """
    with _connect(db_path) as conn:
        if before is not None:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE started_at < ? "
                "ORDER BY started_at DESC LIMIT ?",
                (before.isoformat(), limit),
            ).fetchall()
        else:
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
            main_agent_prompt_label=r["main_agent_prompt_label"],
        )
        for r in rows
    ]


def get_last_session_summary(db_path: Path | None = None) -> str | None:
    """Return the summary of the most recent ended session, or None."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT summary FROM sessions WHERE ended_at IS NOT NULL "
            "ORDER BY ended_at DESC LIMIT 1",
        ).fetchone()
    if row is None or row["summary"] is None:
        return None
    return row["summary"]


def delete_session(session_id: str, db_path: Path | None = None) -> None:
    """Delete a session and all related data (turns, events, tool_calls, llm_events).

    The turns table predates ON DELETE CASCADE, so we delete it explicitly.
    `events` does cascade, but is deleted explicitly too so the row is gone
    even if a connection ever runs with `foreign_keys=OFF`. tool_calls and
    llm_events cascade automatically.
    """
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM events WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


# ── Tool calls ───────────────────────────────────────────────────────────────


def append_tool_call(
    session_id: str,
    tool_name: str,
    arguments: str | None = None,
    result: str | None = None,
    is_error: bool = False,
    db_path: Path | None = None,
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


def record_tool_call(
    session_id: str,
    *,
    tool_name: str,
    arguments: str | None = None,
    result: str | None = None,
    is_error: bool = False,
    provider_call_id: str | None = None,
    group_id: str | None = None,
    agent: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Atomically record one tool execution as a `tool_calls` row + its events.

    Single transaction (fixes the old split write across two LiveKit events):
    inserts the enriched `tool_calls` row, the `tool_call` event (+ a
    `tool_result` event when `result` is not None), back-links
    `tool_calls.triggering_event_id`, and dual-writes the legacy `turns` rows so
    `turns` readers stay green through the migration window. Returns the
    `tool_calls` id. `content_id`/`quality_flag` are derived from the payload.
    `group_id` ties the events of one parallel-tool batch together so replay
    can collapse them into a single assistant message; NULL for a lone call.
    `agent` attributes the events rows to a subagent (e.g. "coach" for tools
    the coaching AgentTask executes); None = main agent.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    content_id = extract_content_id(arguments, result)
    quality_flag = classify_quality(result, is_error=is_error)
    with _connect(db_path) as conn:
        tc_id = int(
            conn.execute(
                "INSERT INTO tool_calls "
                "(session_id, tool_name, arguments, result, is_error, timestamp, "
                "provider_call_id, content_id, quality_flag) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (
                    session_id,
                    tool_name,
                    arguments,
                    result,
                    int(is_error),
                    now,
                    provider_call_id,
                    content_id,
                    quality_flag,
                ),
            ).fetchone()[0]
        )

        call_event_id = int(
            conn.execute(
                "INSERT INTO events "
                "(session_id, seq, timestamp, type, tool_call_ref, group_id, agent) "
                "VALUES (?, ?, ?, 'tool_call', ?, ?, ?)",
                (session_id, _next_seq(conn, session_id), now, tc_id, group_id, agent),
            ).lastrowid
            or 0
        )
        conn.execute(
            "UPDATE tool_calls SET triggering_event_id = ? WHERE id = ?",
            (call_event_id, tc_id),
        )

        # Legacy dual-write: tool_call turn always, tool turn only when a
        # result came back (mirrors the agent's pre-refactor write path).
        conn.execute(
            "INSERT INTO turns (session_id, role, content, timestamp, tool_call_id) "
            "VALUES (?, 'tool_call', ?, ?, ?)",
            (
                session_id,
                f"{tool_name}({arguments[:200] if arguments else ''})",
                now,
                provider_call_id,
            ),
        )
        if result is not None:
            conn.execute(
                "INSERT INTO events "
                "(session_id, seq, timestamp, type, tool_call_ref, group_id, agent) "
                "VALUES (?, ?, ?, 'tool_result', ?, ?, ?)",
                (session_id, _next_seq(conn, session_id), now, tc_id, group_id, agent),
            )
            tool_turn_content = f"[TOOL ERROR]\n{result}" if is_error else result
            conn.execute(
                "INSERT INTO turns (session_id, role, content, timestamp, tool_call_id) "
                "VALUES (?, 'tool', ?, ?, ?)",
                (session_id, tool_turn_content, now, provider_call_id),
            )
        return tc_id


def get_tool_calls(session_id: str, db_path: Path | None = None) -> list[ToolCallRow]:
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
    prompt_label: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Record an LLM call event during a session."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO llm_events "
            "(session_id, model_label, is_fallback, ttft_ms, total_ms, "
            "input_tokens, output_tokens, timestamp, prompt_label) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                model_label,
                int(is_fallback),
                ttft_ms,
                total_ms,
                input_tokens,
                output_tokens,
                now,
                prompt_label,
            ),
        )


def get_llm_events(session_id: str, db_path: Path | None = None) -> list[LLMEventRow]:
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
            prompt_label=r["prompt_label"],
        )
        for r in rows
    ]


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
    topic_prompt_label: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Record a per-turn response-policy selection.

    Frozen as of v0.30.0 — production no longer calls this. The writer
    is kept alive so replay-fixture materialisation in
    `tests/eval/fixtures/replay/_materialise.py` can rebuild
    historically-shaped DBs.

    `topic_prompt_label` snapshots the extraction prompt that produced
    the Topic Card injected this turn — captured at turn time so
    downstream analytics survive subsequent re-extractions. NULL when
    no card was active.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO policy_log
              (session_id, turn_index, intent, opening_angle, hook_anchor,
               next_move_type, topic_content_id, profile_attr_count,
               topic_prompt_label, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                topic_prompt_label,
                now,
            ),
        )


# ── Sub-agent calls ─────────────────────────────────────────────────────────


def append_core_llm_call(
    *,
    session_id: str,
    caller_name: str,
    instruction: str | None,
    content: str,
    output: str,
    model_label: str,
    is_fallback: bool = False,
    schema_name: str | None = None,
    prompt_label: str | None = None,
    duration_ms: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_tokens: int | None = None,
    generation_hash: str | None = None,
    timestamp: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Record a single core.llm call (full input + output payload).

    Called from `core.llm.invoke._emit_telemetry` via the registered
    `CoreLLMCallSink`. Captures the input/output the existing
    `llm_events` row only summarises in token counts. Replay reads this
    directly — no wrapper-regex on `turns.role='tool'`, no cross-DB
    join with `raw_store.contents`, no timestamp-order inference for
    `prompt_label`.

    `timestamp` defaults to `now` (live path). The backfill script passes
    the historical call's timestamp so the row sorts correctly relative
    to the `V032_DEPLOY_TS` cutoff that the replay helper uses to derive
    `CallSource`.
    """
    ts = (
        timestamp
        if timestamp is not None
        else datetime.now(tz=timezone.utc).isoformat()
    )
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO core_llm_calls
              (session_id, caller_name, instruction, content, output,
               schema_name, prompt_label, model_label, is_fallback,
               duration_ms, input_tokens, output_tokens, cached_tokens,
               generation_hash, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                caller_name,
                instruction,
                content,
                output,
                schema_name,
                prompt_label,
                model_label,
                int(is_fallback),
                duration_ms,
                input_tokens,
                output_tokens,
                cached_tokens,
                generation_hash,
                ts,
            ),
        )


def get_prior_discussion(
    content_id: str,
    exclude_session_id: str | None,
    *,
    max_turns: int = 6,
    db_path: Path | None = None,
) -> list[tuple[str, str]]:
    """Tail of the last PRIOR session's conversation about `content_id`.

    Returns up to `max_turns` (role, text) conversation turns that came after
    `content_id` was fetched in the most-recent session other than
    `exclude_session_id`. Empty when no prior session discussed it, or when
    that session had no post-fetch conversation.

    Selection is by fetch boundary, not per-turn content attribution: it takes
    turns after `content_id` was opened. If that prior session fetched this
    content early then moved on to other content, the tail can be dominated by
    — or entirely about — the later content. Bounded by the cap; acceptable for
    the raw MVP (the caller frames the resume as a skippable offer)."""
    with _connect(db_path) as conn:
        srow = conn.execute(
            "SELECT session_id FROM tool_calls "
            "WHERE content_id = ? AND session_id != ? "
            "ORDER BY id DESC LIMIT 1",
            (content_id, exclude_session_id or ""),
        ).fetchone()
        if srow is None:
            return []
        sid = srow["session_id"]
        frow = conn.execute(
            "SELECT MIN(e.seq) AS seq FROM events e "
            "JOIN tool_calls tc ON e.tool_call_ref = tc.id "
            "WHERE e.session_id = ? AND tc.content_id = ?",
            (sid, content_id),
        ).fetchone()
        if frow is None or frow["seq"] is None:
            return []
        rows = conn.execute(
            "SELECT type, content FROM events "
            "WHERE session_id = ? AND seq > ? "
            "AND type IN ('user_msg', 'assistant_msg') "
            "ORDER BY seq",
            (sid, frow["seq"]),
        ).fetchall()
    turns = [
        ("user" if r["type"] == "user_msg" else "assistant", r["content"]) for r in rows
    ]
    return turns[-max_turns:]


def get_core_llm_calls(
    session_id: str,
    *,
    caller_name: str | None = None,
    db_path: Path | None = None,
) -> list[CoreLLMCallRow]:
    """Return core.llm calls for a session, optionally filtered by caller_name."""
    sql = "SELECT * FROM core_llm_calls WHERE session_id = ?"
    params: tuple = (session_id,)
    if caller_name is not None:
        sql += " AND caller_name = ?"
        params = (session_id, caller_name)
    sql += " ORDER BY id"
    with _connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [
        CoreLLMCallRow(
            id=r["id"],
            session_id=r["session_id"],
            caller_name=r["caller_name"],
            instruction=r["instruction"],
            content=r["content"],
            output=r["output"],
            schema_name=r["schema_name"],
            prompt_label=r["prompt_label"],
            model_label=r["model_label"],
            is_fallback=bool(r["is_fallback"]),
            duration_ms=r["duration_ms"],
            input_tokens=r["input_tokens"],
            output_tokens=r["output_tokens"],
            cached_tokens=r["cached_tokens"],
            generation_hash=r["generation_hash"],
            timestamp=datetime.fromisoformat(r["timestamp"]),
        )
        for r in rows
    ]
