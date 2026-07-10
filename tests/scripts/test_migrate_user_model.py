"""scripts/migrate_user_model.py — Phase 2 copy of user tables out of sessions.db."""

import sqlite3

from pathlib import Path

from scripts.migrate_user_model import migrate


def _seed_old_sessions_db(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL DEFAULT 'user', relation TEXT NOT NULL,
                object TEXT NOT NULL, weight REAL NOT NULL DEFAULT 1.0,
                source TEXT NOT NULL DEFAULT 'user', created_at TEXT NOT NULL,
                last_used_at TEXT, valid_from TEXT NOT NULL, valid_to TEXT
            );
            CREATE TABLE facts_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, fact_id INTEGER,
                action TEXT NOT NULL, old_subject TEXT, old_relation TEXT,
                old_object TEXT, new_subject TEXT, new_relation TEXT,
                new_object TEXT, changed_at TEXT NOT NULL,
                changed_by TEXT NOT NULL DEFAULT 'user'
            );
            CREATE TABLE profile_attrs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_subject TEXT NOT NULL DEFAULT 'user', attribute TEXT NOT NULL,
                value TEXT NOT NULL, generated_at TIMESTAMP NOT NULL,
                generator_version TEXT NOT NULL, source_fact_ids TEXT NOT NULL,
                valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP
            );
            CREATE TABLE sessions (session_id TEXT PRIMARY KEY, started_at TEXT);
            INSERT INTO facts (relation, object, created_at, valid_from)
                VALUES ('role', 'data engineer', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
                       ('curiosity', 'RAG evals', '2026-02-01T00:00:00+00:00', '2026-02-01T00:00:00+00:00');
            INSERT INTO facts_history (fact_id, action, changed_at)
                VALUES (1, 'add', '2026-01-01T00:00:00+00:00');
            INSERT INTO profile_attrs (attribute, value, generated_at, generator_version, source_fact_ids, valid_from)
                VALUES ('role', 'data engineer', '2026-03-01T00:00:00+00:00', 'v1', '[1]', '2026-03-01T00:00:00+00:00');
            """
        )


def test_migrate_copies_rows_renames_source_and_stamps_version(tmp_path: Path):
    sessions_db = tmp_path / "sessions.db"
    user_model_db = tmp_path / "user_model.db"
    _seed_old_sessions_db(sessions_db)

    migrate(sessions_db, user_model_db)

    with sqlite3.connect(user_model_db) as conn:
        assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM facts_history").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM profile_attrs").fetchone()[0] == 1
        assert (
            conn.execute("SELECT object FROM facts WHERE relation='role'").fetchone()[0]
            == "data engineer"
        )
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with sqlite3.connect(sessions_db) as conn:
        names = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    # Source tables renamed aside: stale readers fail loudly, rollback still possible.
    assert "facts" not in names and "facts_dormant" in names
    assert "profile_attrs" not in names and "profile_attrs_dormant" in names
    assert "facts_history" not in names and "facts_history_dormant" in names


def test_migrate_is_noop_safe_on_rerun(tmp_path: Path):
    """Second run no-ops cleanly (source tables gone) without touching the copy."""
    sessions_db = tmp_path / "sessions.db"
    user_model_db = tmp_path / "user_model.db"
    _seed_old_sessions_db(sessions_db)
    migrate(sessions_db, user_model_db)

    migrate(sessions_db, user_model_db)
    with sqlite3.connect(user_model_db) as conn:
        assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == 2


def test_migrate_on_fresh_env_still_creates_user_model_db(tmp_path: Path):
    """Fresh environment (sessions.db without user tables): nothing to copy, but
    user_model.db must still be created — datasette lists it as a positional
    file and refuses to start when it's missing."""
    sessions_db = tmp_path / "sessions.db"
    user_model_db = tmp_path / "user_model.db"
    with sqlite3.connect(sessions_db) as conn:
        conn.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY)")

    migrate(sessions_db, user_model_db)

    assert user_model_db.exists()
    with sqlite3.connect(user_model_db) as conn:
        assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == 0
