# src/knowledge/store.py
# Unified SQLite store for all newsletter content — data/raw_store.db.
#
# Tables:
#   newsletters           — One row per newsletter email (all sources)
#   contents              — One row per indexable content item (all sources)

import json
import sqlite3

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.raw_store_db

# ── DDL ───────────────────────────────────────────────────────────────────────

# TODO: rename `newsletters` table → `subscriptions` (and `newsletter_id`/
# `newsletter_date` columns) as a separate cleanup PR. Requires a SQL migration.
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
    entity_status    TEXT NOT NULL DEFAULT 'pending',
    last_accessed_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    -- Partial index on entity_status lives in scripts/migrate_entities_schema.py
    -- (would fail here on pre-migration DBs missing the column). Mirror that
    -- predicate (NOT IN ('indexed', 'skip')) if ever inlined.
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

CREATE TABLE IF NOT EXISTS entities (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    content_id    TEXT NOT NULL REFERENCES contents(content_id) ON DELETE CASCADE,
    mentioned_at  TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE(name, content_id)
);

CREATE INDEX IF NOT EXISTS idx_entities_name    ON entities(name);
CREATE INDEX IF NOT EXISTS idx_entities_content ON entities(content_id);

CREATE TABLE IF NOT EXISTS topic_attrs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id        TEXT NOT NULL,
    attribute         TEXT NOT NULL,
    value             TEXT NOT NULL,
    generated_at      TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    valid_from        TIMESTAMP NOT NULL,
    valid_to          TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_topic_attrs_current
    ON topic_attrs(content_id, attribute) WHERE valid_to IS NULL;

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
    last_accessed_at: datetime
    scrape_status: str = "full"
    fetch_tier: str | None = None
    fetch_attempts: int = 0
    vector_status: str = "pending"
    entity_status: str = "pending"
    stored_at: datetime | None = None


# ── Connection ────────────────────────────────────────────────────────────────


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
        conn.executescript(_DDL)
        conn.commit()
        _initialised.add(db_path)
    try:
        with conn:  # commits on success, rolls back on exception
            yield conn
    finally:
        conn.close()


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
    keys = r.keys()
    return ContentRow(
        content_id=r["content_id"],
        newsletter_id=r["newsletter_id"],
        source_key=r["source_key"],
        content_origin=r["content_origin"]
        if "content_origin" in keys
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
        entity_status=r["entity_status"] if "entity_status" in keys else "pending",
        stored_at=datetime.fromisoformat(r["stored_at"]) if r["stored_at"] else None,
        last_accessed_at=datetime.fromisoformat(r["last_accessed_at"])
        if r["last_accessed_at"]
        else datetime.fromisoformat(r["stored_at"]),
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
    title: str,
    *,
    newsletter_id: int | None = None,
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
                 content_md, scrape_status, fetch_attempts, stored_at, last_accessed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'pending', 0, ?, ?)
            ON CONFLICT(content_id) DO UPDATE SET
                newsletter_id = COALESCE(excluded.newsletter_id, contents.newsletter_id),
                content_date  = COALESCE(excluded.content_date, contents.content_date),
                title         = CASE WHEN excluded.title != '' THEN excluded.title ELSE contents.title END,
                author        = CASE WHEN excluded.author != '' THEN excluded.author ELSE contents.author END,
                url           = COALESCE(excluded.url, contents.url),
                last_accessed_at = excluded.last_accessed_at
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
                 content_md, scrape_status, fetch_tier, fetch_attempts,
                 stored_at, last_accessed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                now,
            ),
        )
        # Check if new status outranks existing — do rank comparison in Python
        row = conn.execute(
            "SELECT scrape_status FROM contents WHERE content_id = ?",
            (content_id,),
        ).fetchone()
        advance = rank_new >= _STATUS_RANK.get(row["scrape_status"], 0) if row else 1

        conn.execute(
            """
            UPDATE contents SET
                newsletter_id  = COALESCE(newsletter_id, ?),
                content_date   = COALESCE(content_date, ?),
                title          = CASE WHEN title != '' THEN title ELSE ? END,
                author         = CASE WHEN author != '' THEN author ELSE ? END,
                url            = COALESCE(url, ?),
                content_md     = CASE WHEN ? THEN ? ELSE content_md END,
                scrape_status  = CASE WHEN ? THEN ? ELSE scrape_status END,
                fetch_tier     = COALESCE(?, fetch_tier),
                fetch_attempts = ?,
                stored_at      = ?,
                last_accessed_at = ?
            WHERE content_id = ?
            """,
            (
                newsletter_id,
                content_date.isoformat() if content_date else None,
                title,
                author,
                url,
                advance,
                content_md,
                advance,
                scrape_status,
                fetch_tier,
                fetch_attempts,
                now,
                now,
                content_id,
            ),
        )


def touch_content(content_id: str, db_path: Path = DB_PATH) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE contents "
            "SET last_accessed_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') "
            "WHERE content_id = ?",
            (content_id,),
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
    """Return the highest-preference row matching ``url``.

    Ordering: subscription rows beat ``content_origin='user'`` rows, then
    by longest ``content_md`` (richest body wins ties). The source-preference
    matters when a URL has been fetched both via a subscription drilldown
    AND a direct user paste — the subscription row knows the source handler
    chain (eg `kp_queue_cache`), the user row doesn't.
    """
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM contents WHERE url = ? "
            "ORDER BY CASE WHEN content_origin = 'user' THEN 1 ELSE 0 END, "
            "length(content_md) DESC LIMIT 1",
            (url,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_content(row)


def get_contents(
    source_key: str | None = None,
    since: date | None = None,
    scrape_status: str | None = None,
    vector_status: str | None = None,
    limit: int | None = None,
    db_path: Path = DB_PATH,
) -> list[ContentRow]:
    clauses: list[str] = []
    params: list[str | int] = []
    if source_key is not None:
        clauses.append("source_key = ?")
        params.append(source_key)
    if since is not None:
        clauses.append("DATE(last_accessed_at) >= ?")
        params.append(since.isoformat())
    if scrape_status is not None:
        clauses.append("scrape_status = ?")
        params.append(scrape_status)
    if vector_status is not None:
        clauses.append("vector_status = ?")
        params.append(vector_status)

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    limit_clause = ""
    if limit is not None:
        limit_clause = " LIMIT ?"
        params.append(limit)
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM contents{where} ORDER BY stored_at DESC{limit_clause}",
            params,
        ).fetchall()
    return [_row_to_content(r) for r in rows]


def set_vector_status(content_id: str, status: str, db_path: Path = DB_PATH) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE contents SET vector_status = ? WHERE content_id = ?",
            (status, content_id),
        )


def delete_content(content_id: str, db_path: Path = DB_PATH) -> None:
    """Delete a content record by its primary key."""
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM contents WHERE content_id = ?", (content_id,))


def update_content_metadata(
    content_id: str,
    *,
    title: str | None = None,
    author: str | None = None,
    content_date: date | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Update editable metadata fields for a content record.

    Only non-None arguments are applied. Fields that participate in
    content_id derivation (url, source_key) are intentionally excluded
    to preserve referential integrity with the vector store.
    """
    sets: list[str] = []
    params: list[str | date] = []
    if title is not None:
        sets.append("title = ?")
        params.append(title)
    if author is not None:
        sets.append("author = ?")
        params.append(author)
    if content_date is not None:
        sets.append("content_date = ?")
        params.append(content_date.isoformat())
    if not sets:
        return
    params.append(content_id)
    with _connect(db_path) as conn:
        conn.execute(
            f"UPDATE contents SET {', '.join(sets)} WHERE content_id = ?",
            params,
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


# ── Topic Card (topic_attrs) ──────────────────────────────────────────────────
#
# Long-format prepared content memory for the per-turn thinking-partner front
# door. One row per (content_id, attribute, validity window); diff-and-close
# on re-extraction
# so prompt evolution (v4 → v5 → v6) preserves history without churning
# unchanged attributes. `candidate_tie_backs` is stored JSON-encoded and
# decoded back to a list on read.


_TOPIC_LIST_ATTRIBUTES: set[str] = {"candidate_tie_backs"}


def get_topic_card_generator_version(
    content_id: str, *, db_path: Path = DB_PATH
) -> str | None:
    """Return the `generator_version` of the currently-valid Topic Card.

    Used by the live agent to snapshot which extraction prompt produced
    the card injected into a given voice turn — written into
    `policy_log.topic_prompt_label` so downstream analytics can join
    sessions back to prompt labels even after re-extraction closes the
    historical row.

    Returns None when the content has no current Topic Card.
    """
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT generator_version FROM topic_attrs "
            "WHERE content_id = ? AND valid_to IS NULL "
            "LIMIT 1",
            (content_id,),
        ).fetchone()
    return row["generator_version"] if row else None


def get_topic_card(
    content_id: str, *, db_path: Path = DB_PATH
) -> dict[str, str | list[str]]:
    """Return the currently-valid Topic Card for `content_id`.

    JSON-encoded list-typed attributes (see `_TOPIC_LIST_ATTRIBUTES`) are
    decoded back to Python lists. Missing content_id → empty dict.
    """
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT attribute, value FROM topic_attrs "
            "WHERE content_id = ? AND valid_to IS NULL",
            (content_id,),
        ).fetchall()
    out: dict[str, str | list[str]] = {}
    for r in rows:
        if r["attribute"] in _TOPIC_LIST_ATTRIBUTES:
            try:
                out[r["attribute"]] = json.loads(r["value"])
            except (ValueError, TypeError):
                out[r["attribute"]] = []
        else:
            out[r["attribute"]] = r["value"]
    return out


def apply_topic_diff(
    content_id: str,
    new_card: dict[str, str | list[str]],
    *,
    generator_version: str,
    db_path: Path = DB_PATH,
) -> None:
    """Apply a regenerated Topic Card via diff-and-close semantics.

    For each attribute in `new_card`: if value differs from currently-valid
    row → close the old row (valid_to = now), insert new row. If unchanged
    → no-op (idempotent — no false history churn). For each currently-valid
    attribute *not* in `new_card`: close it out.

    List-typed attributes are JSON-encoded before storage. Compared by their
    encoded form so unchanged lists do not churn.
    """
    now = datetime.now(tz=timezone.utc).isoformat()

    def _encode(attribute: str, value: object) -> str:
        if attribute in _TOPIC_LIST_ATTRIBUTES:
            return json.dumps(value)
        return str(value)

    with _connect(db_path) as conn:
        current_rows = conn.execute(
            "SELECT id, attribute, value FROM topic_attrs "
            "WHERE content_id = ? AND valid_to IS NULL",
            (content_id,),
        ).fetchall()
        current = {r["attribute"]: (r["id"], r["value"]) for r in current_rows}

        for attribute, value in new_card.items():
            encoded = _encode(attribute, value)
            if attribute in current:
                old_id, old_value = current[attribute]
                if old_value == encoded:
                    continue
                conn.execute(
                    "UPDATE topic_attrs SET valid_to = ? WHERE id = ?",
                    (now, old_id),
                )
            # OR IGNORE so a concurrent extraction losing the race against
            # the partial unique index `idx_topic_attrs_current` no-ops
            # instead of raising IntegrityError. Mirrors apply_profile_diff.
            conn.execute(
                "INSERT OR IGNORE INTO topic_attrs "
                "(content_id, attribute, value, generated_at, "
                "generator_version, valid_from) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (content_id, attribute, encoded, now, generator_version, now),
            )

        for attribute, (old_id, _) in current.items():
            if attribute not in new_card:
                conn.execute(
                    "UPDATE topic_attrs SET valid_to = ? WHERE id = ?",
                    (now, old_id),
                )

        # Extraction is canonical for contents.title; omitted key = no-op.
        new_title = new_card.get("title")
        if isinstance(new_title, str) and new_title:
            conn.execute(
                "UPDATE contents SET title = ? WHERE content_id = ?",
                (new_title, content_id),
            )
