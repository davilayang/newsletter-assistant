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
from knowledge._db import load_schema

DB_PATH: Path = settings.paths.user_model_db

_DDL = load_schema("user_model")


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


_user_tables_initialised: set[Path] = set()
_user_init_lock = threading.Lock()


@contextmanager
def _connect(
    db_path: Path | None = None,
) -> Generator[sqlite3.Connection, None, None]:
    """Wrap `_db._connect` with per-DB-file user-store DDL initialisation.

    Tables managed here cover user-level data (facts/facts_history/profile_attrs/context_pages)
    in their own `data/user_model.db` (moved out of sessions.db in the Phase 2
    migration — `scripts/migrate_user_model.py` copies existing rows). DDL runs
    lazily the first time this is called against a given path.
    """
    path = db_path if db_path is not None else DB_PATH
    with _open_connection(path) as conn:
        # Hold the lock through DDL so concurrent first-callers from
        # run.io_bound's ThreadPoolExecutor don't race past the "already
        # initialised" check before the tables actually exist.
        with _user_init_lock:
            if path not in _user_tables_initialised:
                conn.executescript(_DDL)
                _user_tables_initialised.add(path)
        yield conn


# ── Facts CRUD with history audit hooks ─────────────────────────────────────


def _schedule_profile_regen(db_path: Path | None) -> None:
    """Fire-and-forget trigger for canonical Profile Card regeneration.

    Lazy-imports `knowledge.profile_processor` to avoid a module-load cycle
    (profile_processor itself imports user_store). The dispatch lives in
    the data layer so every caller (voice agent, frontend, MCP, scripts)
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
    db_path: Path | None = None,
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
    db_path: Path | None = None,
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


def get_facts_by_ids(ids: list[int], *, db_path: Path | None = None) -> list[FactRow]:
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
    db_path: Path | None = None,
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


def remove_fact(fact_id: int, *, db_path: Path | None = None) -> None:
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


def touch_fact(fact_id: int, *, db_path: Path | None = None) -> None:
    """Update `last_used_at` to now; called when a fact is injected into context.

    Silent no-op if `fact_id` doesn't exist. Intentionally does NOT append a
    `facts_history` row — touches are recency hints, not audited mutations.
    """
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
    *, user_subject: str = "user", db_path: Path | None = None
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


def is_profile_stale(
    *, user_subject: str = "user", db_path: Path | None = None
) -> bool:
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
    db_path: Path | None = None,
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


# ── Context pages: versioned user-written pages synced from Notion ──────────


@dataclass
class ContextPageRow:
    """The current edition of one Notion context page."""

    notion_page_id: str
    name: str
    aliases: str
    body_md: str
    truncated: bool
    notion_edited_at: str
    synced_at: str
    valid_from: str


def _words(text: str) -> str:
    return " ".join(text.split())


def upsert_context_page(
    notion_page_id: str,
    *,
    name: str,
    aliases: str,
    body_md: str,
    truncated: bool,
    notion_edited_at: str,
    db_path: Path | None = None,
) -> str:
    """Record a page edition: "created" | "new_version" | "unchanged" | "stale".

    Editions compare by words (whitespace runs collapsed). Never fires profile regen.
    "stale" means older than the newest edit of any row of the page; notion_edited_at
    is Notion's last_edited_time string, so strings compare as times.
    """
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Stamped under the write lock, so valid_from orders with other syncs' cutoffs.
        now = datetime.now(tz=timezone.utc).isoformat()
        cur = conn.execute(
            "SELECT id, name, aliases, body_md, notion_edited_at FROM context_pages "
            "WHERE notion_page_id = ? AND valid_to IS NULL",
            (notion_page_id,),
        ).fetchone()
        newest = conn.execute(
            "SELECT MAX(notion_edited_at) FROM context_pages WHERE notion_page_id = ?",
            (notion_page_id,),
        ).fetchone()[0]
        if newest is not None and notion_edited_at < newest:
            return "stale"
        if cur is not None:
            if (
                _words(name) == _words(cur["name"])
                and _words(aliases) == _words(cur["aliases"])
                and _words(body_md) == _words(cur["body_md"])
            ):
                conn.execute(
                    "UPDATE context_pages SET notion_edited_at = ?, synced_at = ?, "
                    "truncated = ? WHERE id = ?",
                    (notion_edited_at, now, int(truncated), cur["id"]),
                )
                return "unchanged"
            conn.execute(
                "UPDATE context_pages SET valid_to = ? WHERE id = ?", (now, cur["id"])
            )
        had_history = cur is not None or (
            conn.execute(
                "SELECT 1 FROM context_pages WHERE notion_page_id = ? LIMIT 1",
                (notion_page_id,),
            ).fetchone()
            is not None
        )
        conn.execute(
            "INSERT INTO context_pages (notion_page_id, name, aliases, body_md, "
            "truncated, notion_edited_at, synced_at, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                notion_page_id,
                name,
                aliases,
                body_md,
                int(truncated),
                notion_edited_at,
                now,
                now,
            ),
        )
    return "new_version" if had_history else "created"


def close_context_pages_except(
    seen_notion_ids: set[str] | frozenset[str],
    *,
    current_before: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Close every current page whose id is not in `seen_notion_ids`; return the count.

    With `current_before` (an ISO timestamp), only rows made current earlier than
    it are closed, so a page another sync made current meanwhile is spared.
    """
    now = datetime.now(tz=timezone.utc).isoformat()
    with _connect(db_path) as conn:
        seen = list(seen_notion_ids)
        not_in = (
            f" AND notion_page_id NOT IN ({','.join('?' * len(seen))})" if seen else ""
        )
        before = " AND valid_from < ?" if current_before else ""
        cur = conn.execute(
            "UPDATE context_pages SET valid_to = ? WHERE valid_to IS NULL"
            + not_in
            + before,
            (now, *seen, *((current_before,) if current_before else ())),
        )
    return cur.rowcount


def list_current_context_pages(*, db_path: Path | None = None) -> list[ContextPageRow]:
    """Current pages, most recently edited first."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM context_pages WHERE valid_to IS NULL "
            "ORDER BY notion_edited_at DESC, id DESC"
        ).fetchall()
    return [
        ContextPageRow(
            notion_page_id=r["notion_page_id"],
            name=r["name"],
            aliases=r["aliases"],
            body_md=r["body_md"],
            truncated=bool(r["truncated"]),
            notion_edited_at=r["notion_edited_at"],
            synced_at=r["synced_at"],
            valid_from=r["valid_from"],
        )
        for r in rows
    ]
