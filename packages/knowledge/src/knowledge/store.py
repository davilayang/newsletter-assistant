# src/knowledge/store.py
# Unified SQLite store for all newsletter content — data/raw_store.db.
#
# Tables:
#   medium_articles       — URL-based articles requiring external fetch
#   the_batch_sections    — Self-contained The Batch sections
#   boring_cashcow_sections — Self-contained Boring Cash Cow sections
#   processing_log        — Gmail message dedup across all sources
#   pipeline_runs         — Pipeline execution history
#
# View:
#   all_content           — UNION ALL across all content tables

from __future__ import annotations

import json
import sqlite3

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

DB_PATH = Path("data/raw_store.db")

# ── Section table routing ─────────────────────────────────────────────────────
# Add one entry per new section-type newsletter source.
_SECTION_TABLE: dict[str, str] = {
    "the_batch": "the_batch_sections",
    "boring_cashcow": "boring_cashcow_sections",
}

# ── DDL ───────────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS processing_log (
    gmail_message_id  TEXT NOT NULL,
    source_key        TEXT NOT NULL,
    processed_at      TIMESTAMP NOT NULL,
    item_count        INTEGER,
    error             TEXT,
    PRIMARY KEY (gmail_message_id, source_key)
);

CREATE TABLE IF NOT EXISTS medium_articles (
    url              TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '',
    author           TEXT NOT NULL DEFAULT '',
    newsletter_date  DATE,
    scraped_at       TIMESTAMP NOT NULL,
    raw_markdown     TEXT NOT NULL DEFAULT '',
    scrape_status    TEXT NOT NULL DEFAULT 'pending',
    vector_status    TEXT NOT NULL DEFAULT 'pending',
    fetch_tier       TEXT,
    fetch_attempts   INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_medium_articles_date
    ON medium_articles(newsletter_date);
CREATE INDEX IF NOT EXISTS idx_medium_articles_scrape_status
    ON medium_articles(scrape_status) WHERE scrape_status != 'full';
CREATE INDEX IF NOT EXISTS idx_medium_articles_vector_status
    ON medium_articles(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');

CREATE TABLE IF NOT EXISTS the_batch_sections (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    newsletter_date  DATE,
    title            TEXT NOT NULL DEFAULT '',
    content_md       TEXT NOT NULL DEFAULT '',
    vector_status    TEXT NOT NULL DEFAULT 'pending',
    stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE(newsletter_date, title)
);

CREATE INDEX IF NOT EXISTS idx_the_batch_sections_date
    ON the_batch_sections(newsletter_date);
CREATE INDEX IF NOT EXISTS idx_the_batch_sections_vector_status
    ON the_batch_sections(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');

CREATE TABLE IF NOT EXISTS boring_cashcow_sections (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    newsletter_date  DATE,
    title            TEXT NOT NULL DEFAULT '',
    content_md       TEXT NOT NULL DEFAULT '',
    vector_status    TEXT NOT NULL DEFAULT 'pending',
    stored_at        TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE(newsletter_date, title)
);

CREATE INDEX IF NOT EXISTS idx_boring_cashcow_sections_date
    ON boring_cashcow_sections(newsletter_date);
CREATE INDEX IF NOT EXISTS idx_boring_cashcow_sections_vector_status
    ON boring_cashcow_sections(vector_status) WHERE vector_status NOT IN ('indexed', 'skip');

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TIMESTAMP NOT NULL,
    finished_at      TIMESTAMP,
    run_date         DATE NOT NULL,
    status           TEXT NOT NULL DEFAULT 'running',
    sources_run      TEXT,
    articles_new     INTEGER DEFAULT 0,
    articles_updated INTEGER DEFAULT 0,
    sections_new     INTEGER DEFAULT 0,
    error            TEXT
);
"""

_CREATE_VIEW = """
CREATE VIEW IF NOT EXISTS all_content AS
    SELECT
        'medium'          AS source_key,
        url               AS id_str,
        title,
        newsletter_date,
        vector_status,
        scraped_at        AS stored_at
    FROM medium_articles
    UNION ALL
    SELECT
        'the_batch'       AS source_key,
        CAST(id AS TEXT)  AS id_str,
        title,
        newsletter_date,
        vector_status,
        stored_at
    FROM the_batch_sections
    UNION ALL
    SELECT
        'boring_cashcow'  AS source_key,
        CAST(id AS TEXT)  AS id_str,
        title,
        newsletter_date,
        vector_status,
        stored_at
    FROM boring_cashcow_sections;
"""


# ── Dataclasses ───────────────────────────────────────────────────────────────


@dataclass
class MediumArticleRow:
    url: str
    title: str
    author: str
    newsletter_date: date | None
    scraped_at: datetime
    raw_markdown: str
    scrape_status: str = "full"
    vector_status: str = "pending"
    fetch_tier: str | None = None
    fetch_attempts: int = 0


@dataclass
class SectionRow:
    id: int
    source_key: str
    newsletter_date: date | None
    title: str
    content_md: str
    vector_status: str
    stored_at: datetime


@dataclass
class ContentSummaryRow:
    source_key: str
    id_str: str
    title: str
    newsletter_date: date | None
    vector_status: str
    stored_at: datetime


# ── Connection ────────────────────────────────────────────────────────────────


_initialised: set[Path] = set()


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    if db_path not in _initialised:
        conn.executescript(_DDL + _CREATE_VIEW)
        conn.commit()
        _initialised.add(db_path)
    return conn


# ── Row parsers ───────────────────────────────────────────────────────────────


def _row_to_medium_article(r: sqlite3.Row) -> MediumArticleRow:
    return MediumArticleRow(
        url=r["url"],
        title=r["title"] or "",
        author=r["author"] or "",
        newsletter_date=date.fromisoformat(r["newsletter_date"])
        if r["newsletter_date"]
        else None,
        scraped_at=datetime.fromisoformat(r["scraped_at"]),
        raw_markdown=r["raw_markdown"] or "",
        scrape_status=r["scrape_status"] or "pending",
        vector_status=r["vector_status"] or "pending",
        fetch_tier=r["fetch_tier"],
        fetch_attempts=r["fetch_attempts"] or 0,
    )


def _row_to_section(r: sqlite3.Row, source_key: str) -> SectionRow:
    return SectionRow(
        id=r["id"],
        source_key=source_key,
        newsletter_date=date.fromisoformat(r["newsletter_date"])
        if r["newsletter_date"]
        else None,
        title=r["title"] or "",
        content_md=r["content_md"] or "",
        vector_status=r["vector_status"] or "pending",
        stored_at=datetime.fromisoformat(r["stored_at"]),
    )


# ── Medium article functions (named, typed) ──────────────────────────────────


def upsert_medium_article(
    url: str,
    title: str,
    author: str,
    newsletter_date: date | None,
    raw_markdown: str,
    scrape_status: str = "full",
    db_path: Path = DB_PATH,
) -> None:
    """Insert or update a Medium article. Idempotent on URL.

    vector_status is intentionally excluded from the update — re-fetching
    never resets an approved/indexed state.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO medium_articles
                (url, title, author, newsletter_date, scraped_at, raw_markdown, scrape_status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                title           = excluded.title,
                author          = excluded.author,
                newsletter_date = excluded.newsletter_date,
                scraped_at      = excluded.scraped_at,
                raw_markdown    = excluded.raw_markdown,
                scrape_status   = excluded.scrape_status
            """,
            (
                url,
                title,
                author,
                newsletter_date.isoformat() if newsletter_date else None,
                now,
                raw_markdown,
                scrape_status,
            ),
        )


def get_medium_article_by_url(
    url: str, db_path: Path = DB_PATH
) -> MediumArticleRow | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM medium_articles WHERE url = ?", (url,)
        ).fetchone()
    if row is None:
        return None
    return _row_to_medium_article(row)


def get_medium_articles(
    since: date | None = None,
    scrape_status: str | None = None,
    vector_status: str | None = None,
    db_path: Path = DB_PATH,
) -> list[MediumArticleRow]:
    clauses: list[str] = []
    params: list[str] = []
    if since is not None:
        clauses.append("COALESCE(newsletter_date, DATE(scraped_at)) >= ?")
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
            f"SELECT * FROM medium_articles{where} ORDER BY scraped_at",
            params,
        ).fetchall()
    return [_row_to_medium_article(r) for r in rows]


def set_medium_scrape_result(
    url: str,
    raw_markdown: str,
    scrape_status: str,
    fetch_tier: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Update scrape result for an article and increment fetch_attempts."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE medium_articles
            SET raw_markdown   = ?,
                scrape_status  = ?,
                fetch_tier     = ?,
                fetch_attempts = fetch_attempts + 1,
                scraped_at     = ?
            WHERE url = ?
            """,
            (
                raw_markdown,
                scrape_status,
                fetch_tier,
                datetime.now(tz=timezone.utc).isoformat(),
                url,
            ),
        )


def set_medium_vector_status(url: str, status: str, db_path: Path = DB_PATH) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE medium_articles SET vector_status = ? WHERE url = ?",
            (status, url),
        )


def count_medium_articles(db_path: Path = DB_PATH) -> int:
    with _connect(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) FROM medium_articles").fetchone()
    return row[0]


# ── Section newsletter functions (generic routing) ────────────────────────────


def _section_table(source_key: str) -> str:
    table = _SECTION_TABLE.get(source_key)
    if table is None:
        raise ValueError(
            f"Unknown section source_key: {source_key!r}. "
            f"Known sources: {list(_SECTION_TABLE)}"
        )
    return table


def upsert_section(
    source_key: str,
    newsletter_date: date | None,
    title: str,
    content_md: str,
    db_path: Path = DB_PATH,
) -> None:
    """Insert or update a section. Idempotent on (newsletter_date, title)."""
    table = _section_table(source_key)
    with _connect(db_path) as conn:
        conn.execute(
            f"""
            INSERT INTO {table} (newsletter_date, title, content_md)
            VALUES (?, ?, ?)
            ON CONFLICT(newsletter_date, title) DO UPDATE SET
                content_md = excluded.content_md,
                stored_at  = strftime('%Y-%m-%dT%H:%M:%SZ','now')
            """,
            (
                newsletter_date.isoformat() if newsletter_date else None,
                title,
                content_md,
            ),
        )


def get_sections(
    source_key: str,
    since: date | None = None,
    vector_status: str | None = None,
    db_path: Path = DB_PATH,
) -> list[SectionRow]:
    table = _section_table(source_key)
    clauses: list[str] = []
    params: list[str] = []
    if since is not None:
        clauses.append("newsletter_date >= ?")
        params.append(since.isoformat())
    if vector_status is not None:
        clauses.append("vector_status = ?")
        params.append(vector_status)

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM {table}{where} ORDER BY newsletter_date, id",
            params,
        ).fetchall()
    return [_row_to_section(r, source_key) for r in rows]


def set_section_vector_status(
    source_key: str,
    section_id: int,
    status: str,
    db_path: Path = DB_PATH,
) -> None:
    table = _section_table(source_key)
    with _connect(db_path) as conn:
        conn.execute(
            f"UPDATE {table} SET vector_status = ? WHERE id = ?",
            (status, section_id),
        )


# ── Cross-source queries (via all_content VIEW) ──────────────────────────────


def get_all_content(
    since: date | None = None,
    db_path: Path = DB_PATH,
) -> list[ContentSummaryRow]:
    with _connect(db_path) as conn:
        if since is None:
            rows = conn.execute(
                "SELECT * FROM all_content ORDER BY stored_at"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM all_content WHERE newsletter_date >= ? ORDER BY stored_at",
                (since.isoformat(),),
            ).fetchall()
    return [
        ContentSummaryRow(
            source_key=r["source_key"],
            id_str=r["id_str"],
            title=r["title"] or "",
            newsletter_date=date.fromisoformat(r["newsletter_date"])
            if r["newsletter_date"]
            else None,
            vector_status=r["vector_status"] or "pending",
            stored_at=datetime.fromisoformat(r["stored_at"]),
        )
        for r in rows
    ]


# ── Processing log ────────────────────────────────────────────────────────────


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


# ── Pipeline runs ─────────────────────────────────────────────────────────────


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
    sections_new: int = 0,
    error: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE pipeline_runs
            SET finished_at      = ?,
                status           = ?,
                articles_new     = ?,
                articles_updated = ?,
                sections_new     = ?,
                error            = ?
            WHERE id = ?
            """,
            (now, status, articles_new, articles_updated, sections_new, error, run_id),
        )
