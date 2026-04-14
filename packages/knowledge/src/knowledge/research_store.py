# src/knowledge/research_store.py
# SQLite store for research panel sessions, messages, contexts, and documents.
# Separate DB (data/research.db) from voice sessions (data/sessions.db).

import sqlite3
import uuid

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path("data/research.db")

# ── Schema ───────────────────────────────────────────────────────────────────

_CREATE_SESSIONS = """
-- One row per research conversation.
-- Tracks the Claude CLI session ID for multi-turn --resume.
CREATE TABLE IF NOT EXISTS sessions (
    research_session_id  TEXT PRIMARY KEY,      -- UUID, generated on first message
    claude_session       TEXT,                   -- Claude CLI --resume session_id
    created_at           TIMESTAMP NOT NULL,
    updated_at           TIMESTAMP NOT NULL      -- bumped on every message or update
);
"""

_CREATE_MESSAGES = """
-- One row per message (user question, Claude response, or error).
-- Ordered by id for replay on page reload.
CREATE TABLE IF NOT EXISTS messages (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    research_session_id  TEXT NOT NULL REFERENCES sessions(research_session_id) ON DELETE CASCADE,
    role                 TEXT NOT NULL CHECK (role IN ('user', 'claude', 'error')),
    content              TEXT NOT NULL,
    document_id          INTEGER REFERENCES documents(id),  -- links to doc Claude wrote this turn
    created_at           TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(research_session_id);
"""

_CREATE_CONTEXTS = """
-- Context items attached to a session (articles, codebase repos, custom text).
-- One session -> many contexts. Used by the context picker UI.
CREATE TABLE IF NOT EXISTS contexts (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    research_session_id  TEXT NOT NULL REFERENCES sessions(research_session_id) ON DELETE CASCADE,
    context_type         TEXT NOT NULL CHECK (context_type IN ('article', 'codebase', 'text')),
    source_id            TEXT,                   -- article content_id or codebase path (NULL for text)
    title                TEXT NOT NULL,           -- display label
    url                  TEXT,                    -- article URL (NULL for codebase/text)
    content_preview      TEXT,                    -- first ~200 chars for card display
    created_at           TIMESTAMP NOT NULL
    -- content_full TEXT (added in V2 migration) — full text for 'text' type contexts;
    -- NULL for articles (content lives in raw_store.db, looked up via source_id)
    -- and codebases (directory path, no inline content).
);
CREATE INDEX IF NOT EXISTS idx_ctx_session ON contexts(research_session_id);
"""

# Additive migrations (idempotent, applied after table creation).
_MIGRATE_CONTEXTS_V2 = [
    # Full text storage for custom text contexts. Articles use raw_store.db
    # via source_id; codebases are directory paths via --add-dir.
    "ALTER TABLE contexts ADD COLUMN content_full TEXT",
]

_CREATE_DOCUMENTS = """
-- Reports and analyses Claude wrote. Stores full markdown content
-- so it survives file deletion. Linked to the message that triggered it.
CREATE TABLE IF NOT EXISTS documents (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    research_session_id  TEXT NOT NULL REFERENCES sessions(research_session_id) ON DELETE CASCADE,
    title                TEXT,                    -- extracted from first heading or filename
    file_path            TEXT NOT NULL,            -- data/research_output/xxx.md
    content              TEXT NOT NULL,            -- full markdown content
    created_at           TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_doc_session ON documents(research_session_id);
"""

# ── Dataclasses ──────────────────────────────────────────────────────────────


@dataclass
class SessionRow:
    research_session_id: str
    claude_session: str | None
    created_at: datetime
    updated_at: datetime


@dataclass
class SessionPreview:
    """Lightweight session info for sidebar display (single-query)."""

    research_session_id: str
    updated_at: datetime
    first_question: str | None
    article_title: str | None
    article_source_id: str | None


@dataclass
class MessageRow:
    id: int
    research_session_id: str
    role: str
    content: str
    document_id: int | None
    created_at: datetime


@dataclass
class ContextRow:
    id: int
    research_session_id: str
    context_type: str
    source_id: str | None
    title: str
    url: str | None
    content_preview: str | None
    content_full: str | None
    created_at: datetime


@dataclass
class DocumentRow:
    id: int
    research_session_id: str
    title: str | None
    file_path: str
    content: str
    created_at: datetime


# ── Connection ───────────────────────────────────────────────────────────────

# Tracks which DB files have already had their schema initialised so we only
# run DDL once per process, not on every connection open.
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
        # Documents must be created before messages (FK dependency).
        conn.executescript(
            _CREATE_SESSIONS + _CREATE_DOCUMENTS + _CREATE_MESSAGES + _CREATE_CONTEXTS
        )
        # Additive column migrations (idempotent)
        for stmt in _MIGRATE_CONTEXTS_V2:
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


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


# ── Sessions ─────────────────────────────────────────────────────────────────


def create_session(db_path: Path = DB_PATH) -> str:
    """Create a new research session. Returns the research_session_id."""
    research_session_id = uuid.uuid4().hex
    now = _now()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO sessions (research_session_id, created_at, updated_at) "
            "VALUES (?, ?, ?)",
            (research_session_id, now, now),
        )
    return research_session_id


_UNSET = object()


def update_session(
    research_session_id: str,
    *,
    claude_session: str | None | object = _UNSET,
    db_path: Path = DB_PATH,
) -> None:
    """Update session fields. Only provided kwargs are written. Always bumps updated_at.

    Pass claude_session=None to explicitly clear it (set to NULL).
    Omit claude_session to leave it unchanged.
    """
    sets: list[str] = ["updated_at = ?"]
    params: list[str | None] = [_now()]

    if claude_session is not _UNSET:
        sets.append("claude_session = ?")
        params.append(claude_session)  # type: ignore[arg-type]

    params.append(research_session_id)
    with _connect(db_path) as conn:
        conn.execute(
            f"UPDATE sessions SET {', '.join(sets)} " "WHERE research_session_id = ?",
            params,
        )


def get_session(research_session_id: str, db_path: Path = DB_PATH) -> SessionRow | None:
    """Return a single session by ID, or None if not found."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE research_session_id = ?",
            (research_session_id,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_session(row)


def get_recent_sessions(limit: int = 20, db_path: Path = DB_PATH) -> list[SessionRow]:
    """Return the most recently active sessions, newest first."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_row_to_session(r) for r in rows]


def get_recent_sessions_with_preview(
    limit: int = 20, db_path: Path = DB_PATH
) -> list[SessionPreview]:
    """Return recent sessions with first question and article title in a single query."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                s.research_session_id,
                s.updated_at,
                (SELECT m.content FROM messages m
                 WHERE m.research_session_id = s.research_session_id
                   AND m.role = 'user'
                 ORDER BY m.id LIMIT 1) AS first_question,
                (SELECT c.title FROM contexts c
                 WHERE c.research_session_id = s.research_session_id
                   AND c.context_type = 'article'
                 ORDER BY c.id LIMIT 1) AS article_title,
                (SELECT c.source_id FROM contexts c
                 WHERE c.research_session_id = s.research_session_id
                   AND c.context_type = 'article'
                 ORDER BY c.id LIMIT 1) AS article_source_id
            FROM sessions s
            ORDER BY s.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [
        SessionPreview(
            research_session_id=r["research_session_id"],
            updated_at=datetime.fromisoformat(r["updated_at"]),
            first_question=r["first_question"],
            article_title=r["article_title"],
            article_source_id=r["article_source_id"],
        )
        for r in rows
    ]


def delete_session(research_session_id: str, db_path: Path = DB_PATH) -> None:
    """Delete a session. Messages, contexts, and documents cascade."""
    with _connect(db_path) as conn:
        conn.execute(
            "DELETE FROM sessions WHERE research_session_id = ?",
            (research_session_id,),
        )


def _row_to_session(row: sqlite3.Row) -> SessionRow:
    return SessionRow(
        research_session_id=row["research_session_id"],
        claude_session=row["claude_session"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


# ── Messages ─────────────────────────────────────────────────────────────────


_VALID_ROLES = {"user", "claude", "error"}


def add_message(
    research_session_id: str,
    role: str,
    content: str,
    document_id: int | None = None,
    db_path: Path = DB_PATH,
) -> int:
    """Append a message to a session. Returns the new message id."""
    if role not in _VALID_ROLES:
        raise ValueError(f"Invalid role {role!r}, expected one of {_VALID_ROLES}")
    now = _now()
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO messages "
            "(research_session_id, role, content, document_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (research_session_id, role, content, document_id, now),
        )
        # Bump session updated_at
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE research_session_id = ?",
            (now, research_session_id),
        )
    return cur.lastrowid  # type: ignore[return-value]


def get_messages(research_session_id: str, db_path: Path = DB_PATH) -> list[MessageRow]:
    """Return all messages for a session, ordered chronologically."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE research_session_id = ? ORDER BY id",
            (research_session_id,),
        ).fetchall()
    return [_row_to_message(r) for r in rows]


def _row_to_message(row: sqlite3.Row) -> MessageRow:
    return MessageRow(
        id=row["id"],
        research_session_id=row["research_session_id"],
        role=row["role"],
        content=row["content"],
        document_id=row["document_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


# ── Contexts ─────────────────────────────────────────────────────────────────


_VALID_CONTEXT_TYPES = {"article", "codebase", "text"}


def add_context(
    research_session_id: str,
    context_type: str,
    title: str,
    source_id: str | None = None,
    url: str | None = None,
    content_preview: str | None = None,
    content_full: str | None = None,
    db_path: Path = DB_PATH,
) -> int | None:
    """Add a context item to a session. Returns the new context id.

    Returns None if a duplicate context (same session + type + source_id)
    already exists.
    """
    if context_type not in _VALID_CONTEXT_TYPES:
        raise ValueError(
            f"Invalid context_type {context_type!r}, "
            f"expected one of {_VALID_CONTEXT_TYPES}"
        )
    now = _now()
    with _connect(db_path) as conn:
        # Duplicate check for contexts with a source_id
        if source_id is not None:
            existing = conn.execute(
                "SELECT id FROM contexts "
                "WHERE research_session_id = ? AND context_type = ? AND source_id = ?",
                (research_session_id, context_type, source_id),
            ).fetchone()
            if existing:
                return None
        cur = conn.execute(
            "INSERT INTO contexts "
            "(research_session_id, context_type, source_id, title, url, "
            "content_preview, content_full, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                research_session_id,
                context_type,
                source_id,
                title,
                url,
                content_preview,
                content_full,
                now,
            ),
        )
    return cur.lastrowid  # type: ignore[return-value]


def get_contexts(research_session_id: str, db_path: Path = DB_PATH) -> list[ContextRow]:
    """Return all context items for a session, ordered by creation."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM contexts WHERE research_session_id = ? ORDER BY id",
            (research_session_id,),
        ).fetchall()
    return [_row_to_context(r) for r in rows]


def remove_context(context_id: int, db_path: Path = DB_PATH) -> None:
    """Remove a single context item."""
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM contexts WHERE id = ?", (context_id,))


def _row_to_context(row: sqlite3.Row) -> ContextRow:
    return ContextRow(
        id=row["id"],
        research_session_id=row["research_session_id"],
        context_type=row["context_type"],
        source_id=row["source_id"],
        title=row["title"],
        url=row["url"],
        content_preview=row["content_preview"],
        content_full=row["content_full"] if "content_full" in row.keys() else None,
        created_at=datetime.fromisoformat(row["created_at"]),
    )


# ── Documents ────────────────────────────────────────────────────────────────


def add_document(
    research_session_id: str,
    file_path: str,
    content: str,
    title: str | None = None,
    db_path: Path = DB_PATH,
) -> int:
    """Store a document Claude wrote. Returns the new document id."""
    now = _now()
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO documents "
            "(research_session_id, title, file_path, content, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (research_session_id, title, file_path, content, now),
        )
    return cur.lastrowid  # type: ignore[return-value]


def get_documents(
    research_session_id: str, db_path: Path = DB_PATH
) -> list[DocumentRow]:
    """Return all documents for a session, ordered by creation."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM documents WHERE research_session_id = ? ORDER BY id",
            (research_session_id,),
        ).fetchall()
    return [_row_to_document(r) for r in rows]


def get_latest_document(
    research_session_id: str, db_path: Path = DB_PATH
) -> DocumentRow | None:
    """Return the most recently written document for a session, or None."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE research_session_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (research_session_id,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_document(row)


def _row_to_document(row: sqlite3.Row) -> DocumentRow:
    return DocumentRow(
        id=row["id"],
        research_session_id=row["research_session_id"],
        title=row["title"],
        file_path=row["file_path"],
        content=row["content"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
