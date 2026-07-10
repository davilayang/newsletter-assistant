"""scripts/migrate_drop_turns.py — Phase 3 backfill + rename of legacy turns."""

import sqlite3

from pathlib import Path

from scripts.migrate_drop_turns import migrate


def _seed_pre_cutover_sessions_db(path: Path) -> None:
    """sessions.db as a pre-cutover deployment left it: turns populated,
    events partially backfilled (one session dual-written, one legacy)."""
    from knowledge.session_store import _connect, _session_tables_initialised

    _session_tables_initialised.discard(path)
    with _connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE turns (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id    TEXT NOT NULL REFERENCES sessions(session_id),
                role          TEXT NOT NULL,
                content       TEXT NOT NULL,
                timestamp     TIMESTAMP NOT NULL,
                tool_call_id  TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO sessions (session_id, started_at) "
            "VALUES ('legacy', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO turns (session_id, role, content, timestamp) "
            "VALUES ('legacy', 'user', 'old question', '2026-01-01T00:00:01+00:00')"
        )
        conn.execute(
            "INSERT INTO turns (session_id, role, content, timestamp) "
            "VALUES ('legacy', 'assistant', 'old answer', '2026-01-01T00:00:02+00:00')"
        )


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def test_migrate_backfills_events_renames_turns_and_stamps_version(
    tmp_path: Path,
) -> None:
    db = tmp_path / "sessions.db"
    _seed_pre_cutover_sessions_db(db)

    migrate(db)

    tables = _tables(db)
    assert "turns" not in tables
    assert "turns_dormant" in tables
    with sqlite3.connect(db) as conn:
        events = conn.execute(
            "SELECT type, content FROM events WHERE session_id='legacy' ORDER BY seq"
        ).fetchall()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert events == [("user_msg", "old question"), ("assistant_msg", "old answer")]
    assert version == 3


def test_migrate_rerun_is_noop(tmp_path: Path) -> None:
    db = tmp_path / "sessions.db"
    _seed_pre_cutover_sessions_db(db)
    migrate(db)

    migrate(db)

    with sqlite3.connect(db) as conn:
        n = conn.execute(
            "SELECT count(*) FROM events WHERE session_id='legacy'"
        ).fetchone()[0]
    assert n == 2
    assert "turns_dormant" in _tables(db)


def test_migrate_fresh_environment_stamps_version_only(tmp_path: Path) -> None:
    # A post-cutover DB (created by the new DDL) has no turns table at all.
    from knowledge.session_store import _session_tables_initialised, create_session

    db = tmp_path / "sessions.db"
    _session_tables_initialised.discard(db)
    create_session("s1", db_path=db)

    migrate(db)

    tables = _tables(db)
    assert "turns" not in tables
    assert "turns_dormant" not in tables
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
