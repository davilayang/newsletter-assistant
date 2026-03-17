# src/knowledge/session_store.py
# SQLite store for voice session transcripts and user preferences.

import sqlite3

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path("data/sessions.db")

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

_CREATE_PREFERENCES = """
CREATE TABLE IF NOT EXISTS preferences (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    instruction   TEXT NOT NULL UNIQUE,
    created_at    TIMESTAMP NOT NULL
);
"""


@dataclass
class SessionRow:
    session_id: str
    started_at: datetime
    ended_at: datetime | None
    summary: str | None


@dataclass
class TurnRow:
    id: int
    session_id: str
    role: str
    content: str
    timestamp: datetime


_conn_cache: dict[Path, sqlite3.Connection] = {}


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    if db_path in _conn_cache:
        return _conn_cache[db_path]
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(_CREATE_SESSIONS + _CREATE_TURNS + _CREATE_PREFERENCES)
    conn.commit()
    _conn_cache[db_path] = conn
    return conn


def create_session(session_id: str, db_path: Path = DB_PATH) -> None:
    """Create a new session record."""
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions (session_id, started_at) VALUES (?, ?)",
            (session_id, now),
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
    """Delete a session and all its turns."""
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


# ── Preferences (natural language instructions) ─────────────────────────────


@dataclass
class PreferenceRow:
    id: int
    instruction: str
    created_at: datetime


def add_preference(instruction: str, db_path: Path = DB_PATH) -> int:
    """Add a natural-language preference instruction. Returns the new row id.

    If an identical instruction already exists, returns its existing id.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO preferences (instruction, created_at)
            VALUES (?, ?)
            ON CONFLICT(instruction) DO NOTHING
            """,
            (instruction, now),
        )
        row = conn.execute(
            "SELECT id FROM preferences WHERE instruction = ?", (instruction,)
        ).fetchone()
    return row["id"]


def list_preferences(db_path: Path = DB_PATH) -> list[PreferenceRow]:
    """Return all preference instructions, oldest first."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, instruction, created_at FROM preferences ORDER BY id"
        ).fetchall()
    return [
        PreferenceRow(
            id=r["id"],
            instruction=r["instruction"],
            created_at=datetime.fromisoformat(r["created_at"]),
        )
        for r in rows
    ]


def remove_preference(pref_id: int, db_path: Path = DB_PATH) -> None:
    """Delete a preference by id."""
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM preferences WHERE id = ?", (pref_id,))
