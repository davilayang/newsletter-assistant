# src/knowledge/store.py
# Unified SQLite store for all newsletter content — data/raw_store.db.
#
# Tables:
#   newsletters           — One row per newsletter email (all sources)
#   contents              — One row per indexable content item (all sources)
#   processing_log        — (deprecated) Gmail message dedup — moving to Dagster
#   pipeline_runs         — (deprecated) Pipeline execution history — moving to Dagster

import json
import sqlite3

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

DB_PATH = Path("data/raw_store.db")

# ── DDL ───────────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS newsletters (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_message_id TEXT,
    source_key       TEXT NOT NULL,
    newsletter_date  DATE,
    subject          TEXT NOT NULL DEFAULT '',
    content_md       TEXT NOT NULL DEFAULT '',
    stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE(source_key, newsletter_date)
);

CREATE INDEX IF NOT EXISTS idx_newsletters_source_date
    ON newsletters(source_key, newsletter_date);

CREATE TABLE IF NOT EXISTS contents (
    content_id       TEXT PRIMARY KEY,
    newsletter_id    INTEGER REFERENCES newsletters(id),
    source_key       TEXT NOT NULL,
    content_origin   TEXT NOT NULL DEFAULT 'newsletter',
    content_date     DATE,
    title            TEXT NOT NULL DEFAULT '',
    author           TEXT NOT NULL DEFAULT '',
    url              TEXT,
    content_md       TEXT NOT NULL DEFAULT '',
    scrape_status    TEXT NOT NULL DEFAULT 'full',
    fetch_tier       TEXT,
    fetch_attempts   INTEGER NOT NULL DEFAULT 0,
    vector_status    TEXT NOT NULL DEFAULT 'pending',
    stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_contents_newsletter_id
    ON contents(newsletter_id);
CREATE INDEX IF NOT EXISTS idx_contents_source_date
    ON contents(source_key, content_date);
CREATE INDEX IF NOT EXISTS idx_contents_vector_status
    ON contents(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');
CREATE INDEX IF NOT EXISTS idx_contents_origin
    ON contents(content_origin);

-- DEPRECATED: will be removed when migrating to Dagster-based pipeline
CREATE TABLE IF NOT EXISTS processing_log (
    gmail_message_id  TEXT NOT NULL,
    source_key        TEXT NOT NULL,
    processed_at      TIMESTAMP NOT NULL,
    item_count        INTEGER,
    error             TEXT,
    PRIMARY KEY (gmail_message_id, source_key)
);

-- DEPRECATED: will be removed when migrating to Dagster-based pipeline
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TIMESTAMP NOT NULL,
    finished_at      TIMESTAMP,
    run_date         DATE NOT NULL,
    status           TEXT NOT NULL DEFAULT 'running',
    sources_run      TEXT,
    articles_new     INTEGER DEFAULT 0,
    articles_updated INTEGER DEFAULT 0,
    newsletters_new  INTEGER DEFAULT 0,
    error            TEXT
);
"""


# ── Dataclasses ───────────────────────────────────────────────────────────────


@dataclass
class NewsletterRow:
    id: int
    source_key: str
    newsletter_date: date | None
    subject: str
    content_md: str
    stored_at: datetime
    gmail_message_id: str | None = None


@dataclass
class ContentRow:
    content_id: str
    newsletter_id: int | None
    source_key: str
    content_origin: str
    content_date: date | None
    title: str
    author: str
    url: str | None
    content_md: str
    scrape_status: str = "full"
    fetch_tier: str | None = None
    fetch_attempts: int = 0
    vector_status: str = "pending"
    stored_at: datetime | None = None


# ── Connection ────────────────────────────────────────────────────────────────


_initialised: set[Path] = set()


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    if db_path not in _initialised:
        conn.executescript(_DDL)
        conn.commit()
        _initialised.add(db_path)
    return conn


# ── Row parsers ───────────────────────────────────────────────────────────────


def _row_to_newsletter(r: sqlite3.Row) -> NewsletterRow:
    return NewsletterRow(
        id=r["id"],
        source_key=r["source_key"],
        newsletter_date=date.fromisoformat(r["newsletter_date"])
        if r["newsletter_date"]
        else None,
        subject=r["subject"] or "",
        content_md=r["content_md"] or "",
        stored_at=datetime.fromisoformat(r["stored_at"]),
        gmail_message_id=r["gmail_message_id"],
    )


def _row_to_content(r: sqlite3.Row) -> ContentRow:
    return ContentRow(
        content_id=r["content_id"],
        newsletter_id=r["newsletter_id"],
        source_key=r["source_key"],
        content_origin=r["content_origin"]
        if "content_origin" in r.keys()
        else "newsletter",
        content_date=date.fromisoformat(r["content_date"])
        if r["content_date"]
        else None,
        title=r["title"] or "",
        author=r["author"] or "",
        url=r["url"],
        content_md=r["content_md"] or "",
        scrape_status=r["scrape_status"] or "full",
        fetch_tier=r["fetch_tier"],
        fetch_attempts=r["fetch_attempts"] or 0,
        vector_status=r["vector_status"] or "pending",
        stored_at=datetime.fromisoformat(r["stored_at"]) if r["stored_at"] else None,
    )


# ── Content ID helpers ────────────────────────────────────────────────────────


def make_content_id(source_key: str, identity: str) -> str:
    """Build a deterministic content ID: '{source_key}::{identity}'."""
    return f"{source_key}::{identity}"


# ── Newsletter functions ──────────────────────────────────────────────────────


def upsert_newsletter(
    source_key: str,
    newsletter_date: date | None,
    subject: str,
    content_md: str,
    gmail_message_id: str | None = None,
    db_path: Path = DB_PATH,
) -> int:
    """Insert or update a newsletter email. Idempotent on (source_key, newsletter_date).

    Returns the newsletter row id.
    """
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO newsletters (source_key, newsletter_date, subject, content_md, gmail_message_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_key, newsletter_date) DO UPDATE SET
                subject            = excluded.subject,
                content_md         = excluded.content_md,
                gmail_message_id   = COALESCE(excluded.gmail_message_id, newsletters.gmail_message_id),
                stored_at          = strftime('%Y-%m-%dT%H:%M:%SZ','now')
            """,
            (
                source_key,
                newsletter_date.isoformat() if newsletter_date else None,
                subject,
                content_md,
                gmail_message_id,
            ),
        )
        if newsletter_date:
            row = conn.execute(
                "SELECT id FROM newsletters WHERE source_key = ? AND newsletter_date = ?",
                (source_key, newsletter_date.isoformat()),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM newsletters WHERE source_key = ? AND newsletter_date IS NULL",
                (source_key,),
            ).fetchone()
        return row["id"]


def get_newsletters(
    source_key: str | None = None,
    since: date | None = None,
    db_path: Path = DB_PATH,
) -> list[NewsletterRow]:
    clauses: list[str] = []
    params: list[str] = []
    if source_key is not None:
        clauses.append("source_key = ?")
        params.append(source_key)
    if since is not None:
        clauses.append("newsletter_date >= ?")
        params.append(since.isoformat())

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM newsletters{where} ORDER BY newsletter_date, id",
            params,
        ).fetchall()
    return [_row_to_newsletter(r) for r in rows]


# ── Content functions ─────────────────────────────────────────────────────────


def upsert_content_stub(
    content_id: str,
    source_key: str,
    newsletter_id: int,
    title: str,
    author: str = "",
    url: str | None = None,
    content_date: date | None = None,
    content_origin: str = "newsletter",
    db_path: Path = DB_PATH,
) -> None:
    """Register an article seen in a newsletter listing. Safe to call repeatedly.

    Creates the row with scrape_status='pending' if it does not exist.
    On conflict, refreshes listing metadata (title, author, newsletter_id,
    content_date) but never touches content_md, scrape_status, or fetch_attempts.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO contents
                (content_id, newsletter_id, source_key, content_origin,
                 content_date, title, author, url,
                 content_md, scrape_status, fetch_attempts, stored_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'pending', 0, ?)
            ON CONFLICT(content_id) DO UPDATE SET
                newsletter_id = COALESCE(excluded.newsletter_id, contents.newsletter_id),
                content_date  = COALESCE(excluded.content_date, contents.content_date),
                title         = CASE WHEN excluded.title != '' THEN excluded.title ELSE contents.title END,
                author        = CASE WHEN excluded.author != '' THEN excluded.author ELSE contents.author END,
                url           = COALESCE(excluded.url, contents.url)
            """,
            (
                content_id,
                newsletter_id,
                source_key,
                content_origin,
                content_date.isoformat() if content_date else None,
                title,
                author,
                url,
                now,
            ),
        )


# Status rank used by upsert_content_result to prevent status regression.
_STATUS_RANK = {"pending": 0, "snippet_only": 1, "partial": 2, "full": 3}


def upsert_content_result(
    content_id: str,
    source_key: str,
    content_md: str,
    scrape_status: str,
    fetch_tier: str | None = None,
    fetch_attempts: int = 1,
    title: str = "",
    author: str = "",
    url: str | None = None,
    content_date: date | None = None,
    newsletter_id: int | None = None,
    content_origin: str = "newsletter",
    db_path: Path = DB_PATH,
) -> None:
    """Record the result of a fetch attempt for a content item.

    Status can only advance (pending → snippet_only → partial → full).
    Preserves existing title/author when the incoming value is empty.
    fetch_attempts is set to the provided value, not accumulated.
    vector_status is never touched.
    """
    rank_new = _STATUS_RANK.get(scrape_status, 0)
    now = datetime.now(tz=timezone.utc).isoformat()

    with _connect(db_path) as conn:
        # Ensure the row exists (no-op if already present)
        conn.execute(
            """
            INSERT OR IGNORE INTO contents
                (content_id, newsletter_id, source_key, content_origin,
                 content_date, title, author, url,
                 content_md, scrape_status, fetch_tier, fetch_attempts, stored_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                content_id,
                newsletter_id,
                source_key,
                content_origin,
                content_date.isoformat() if content_date else None,
                title,
                author,
                url,
                content_md,
                scrape_status,
                fetch_tier,
                fetch_attempts,
                now,
            ),
        )
        # Conditionally update — status only advances, title/author preserved
        conn.execute(
            """
            UPDATE contents SET
                newsletter_id  = COALESCE(newsletter_id, ?),
                content_date   = COALESCE(content_date, ?),
                title          = CASE WHEN title != '' THEN title ELSE ? END,
                author         = CASE WHEN author != '' THEN author ELSE ? END,
                url            = COALESCE(url, ?),
                content_md     = CASE WHEN ? > (
                    SELECT CASE scrape_status
                        WHEN 'pending' THEN 0 WHEN 'snippet_only' THEN 1
                        WHEN 'partial' THEN 2 WHEN 'full' THEN 3 ELSE 0
                    END FROM contents WHERE content_id = ?
                ) THEN ? ELSE content_md END,
                scrape_status  = CASE WHEN ? > (
                    SELECT CASE scrape_status
                        WHEN 'pending' THEN 0 WHEN 'snippet_only' THEN 1
                        WHEN 'partial' THEN 2 WHEN 'full' THEN 3 ELSE 0
                    END FROM contents WHERE content_id = ?
                ) THEN ? ELSE scrape_status END,
                fetch_tier     = COALESCE(?, fetch_tier),
                fetch_attempts = ?,
                stored_at      = ?
            WHERE content_id = ?
            """,
            (
                newsletter_id,
                content_date.isoformat() if content_date else None,
                title,
                author,
                url,
                rank_new,
                content_id,
                content_md,  # content_md CASE
                rank_new,
                content_id,
                scrape_status,  # scrape_status CASE
                fetch_tier,
                fetch_attempts,
                now,
                content_id,
            ),
        )


def get_content_by_id(content_id: str, db_path: Path = DB_PATH) -> ContentRow | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM contents WHERE content_id = ?", (content_id,)
        ).fetchone()
    if row is None:
        return None
    return _row_to_content(row)


def get_content_by_url(url: str, db_path: Path = DB_PATH) -> ContentRow | None:
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM contents WHERE url = ?", (url,)).fetchone()
    if row is None:
        return None
    return _row_to_content(row)


def get_contents(
    source_key: str | None = None,
    since: date | None = None,
    scrape_status: str | None = None,
    vector_status: str | None = None,
    db_path: Path = DB_PATH,
) -> list[ContentRow]:
    clauses: list[str] = []
    params: list[str] = []
    if source_key is not None:
        clauses.append("source_key = ?")
        params.append(source_key)
    if since is not None:
        clauses.append("COALESCE(content_date, DATE(stored_at)) >= ?")
        params.append(since.isoformat())
    if scrape_status is not None:
        clauses.append("scrape_status = ?")
        params.append(scrape_status)
    if vector_status is not None:
        clauses.append("vector_status = ?")
        params.append(vector_status)

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM contents{where} ORDER BY stored_at",
            params,
        ).fetchall()
    return [_row_to_content(r) for r in rows]


def set_vector_status(content_id: str, status: str, db_path: Path = DB_PATH) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE contents SET vector_status = ? WHERE content_id = ?",
            (status, content_id),
        )


def count_contents(source_key: str | None = None, db_path: Path = DB_PATH) -> int:
    clauses = ["scrape_status != 'pending'"]
    params: list[str] = []
    if source_key:
        clauses.append("source_key = ?")
        params.append(source_key)
    where = " WHERE " + " AND ".join(clauses)
    with _connect(db_path) as conn:
        row = conn.execute(f"SELECT COUNT(*) FROM contents{where}", params).fetchone()
    return row[0]


# ── Deprecated: Processing log ───────────────────────────────────────────────
# These functions will be removed when migrating to Dagster-based pipeline.


def is_processed(
    gmail_message_id: str,
    source_key: str,
    db_path: Path = DB_PATH,
) -> bool:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM processing_log WHERE gmail_message_id = ? AND source_key = ?",
            (gmail_message_id, source_key),
        ).fetchone()
    return row is not None


def mark_processed(
    gmail_message_id: str,
    source_key: str,
    item_count: int = 0,
    error: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO processing_log (gmail_message_id, source_key, processed_at, item_count, error)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(gmail_message_id, source_key) DO NOTHING
            """,
            (gmail_message_id, source_key, now, item_count, error),
        )


# ── Deprecated: Pipeline runs ────────────────────────────────────────────────
# These functions will be removed when migrating to Dagster-based pipeline.


def open_pipeline_run(
    run_date: date,
    sources: list[str],
    db_path: Path = DB_PATH,
) -> int:
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO pipeline_runs (started_at, run_date, sources_run)
            VALUES (?, ?, ?)
            """,
            (now, run_date.isoformat(), json.dumps(sources)),
        )
        return cursor.lastrowid  # type: ignore[return-value]


def close_pipeline_run(
    run_id: int,
    status: str,
    articles_new: int = 0,
    articles_updated: int = 0,
    newsletters_new: int = 0,
    error: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE pipeline_runs
            SET finished_at       = ?,
                status            = ?,
                articles_new      = ?,
                articles_updated  = ?,
                newsletters_new   = ?,
                error             = ?
            WHERE id = ?
            """,
            (
                now,
                status,
                articles_new,
                articles_updated,
                newsletters_new,
                error,
                run_id,
            ),
        )
