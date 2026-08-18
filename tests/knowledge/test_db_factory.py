# tests/knowledge/test_db_factory.py
"""knowledge._db.make_lazy_connect — factory behaviour regression suite."""

import sqlite3
import threading

from datetime import date
from pathlib import Path

import pytest

from knowledge import store
from knowledge._db import (
    _connect,
    _ensure_wal,
    get_user_version,
    make_lazy_connect,
    set_user_version,
)


def test_connect_sets_busy_timeout_5000(tmp_path: Path) -> None:
    """Writer contention must wait 5s, not fail instantly with SQLITE_BUSY."""
    with _connect(tmp_path / "t.db") as conn:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_user_version_baseline_zero_and_settable(tmp_path: Path) -> None:
    """Fresh DB reports schema version 0; set_user_version persists across connections."""
    db = tmp_path / "v.db"
    with _connect(db) as conn:
        assert get_user_version(conn) == 0
        set_user_version(conn, 2)
    with _connect(db) as conn:
        assert get_user_version(conn) == 2


def test_make_lazy_connect_late_binding_db_path_monkeypatch(tmp_path: Path) -> None:
    """Monkeypatching `store.DB_PATH` AFTER import must drive new writes.

    Caught live by the PR #390 end-to-end probe — the initial factory
    captured `default_db_path` at factory-call time, silently ignoring
    monkeypatches. The fix passes `default_db_path=lambda: DB_PATH` so the
    lambda's free variable resolves against the module attribute on each
    call.
    """
    db = tmp_path / "corpus_late_bind.db"
    original = store.DB_PATH
    store.DB_PATH = db
    try:
        nid = store.upsert_newsletter("medium", date(2026, 6, 19), "T", "body")
    finally:
        store.DB_PATH = original
    assert db.exists()
    assert nid > 0


def test_make_lazy_connect_concurrent_first_call_is_lock_guarded(
    tmp_path: Path,
) -> None:
    """8 threads racing a fresh DB must bootstrap the schema exactly once, and
    every thread must then observe a complete schema.

    Two independent proofs that the factory's set+lock guard serialised the
    bootstrap: `post_init` runs inside the guard, so it must fire exactly once;
    and the DDL deliberately omits `IF NOT EXISTS`, so a second `executescript`
    would raise "table already exists" (the guard's `ddl` is not wrapped in the
    `OperationalError`-swallowing try that `_apply_migrations` uses).

    Deliberately does NOT assert that 8 concurrent WRITERS all succeed. That
    property belongs to SQLite's single-writer lock, not to this factory, and
    asserting it made the previous version of this test fail intermittently
    (~2 runs in 7 of the full `pytest -n auto` suite) with
    `OperationalError: database is locked`.

    The DB is also touched ONCE before the race. `_connect` runs
    `PRAGMA journal_mode=WAL` on every connection, and switching a brand-new
    file to WAL needs an exclusive lock that SQLite refuses with an immediate
    SQLITE_BUSY — the busy handler is not consulted, so the 5s `busy_timeout`
    does not help and the loser fails in milliseconds. Racing 8 first-ever
    connections therefore tests SQLite's WAL conversion, not this guard.
    Warming the file first makes WAL already-set for every racing connection
    (`journal_mode` is persistent), leaving the DDL bootstrap as the only thing
    under test.
    """
    db = tmp_path / "race.db"
    init_calls: list[int] = []
    lazy_connect = make_lazy_connect(
        ddl="CREATE TABLE t (id INTEGER PRIMARY KEY);",
        default_db_path=db,
        post_init=lambda conn: init_calls.append(1),
    )
    errors: list[str] = []
    seen: list[int] = []

    def worker() -> None:
        try:
            with lazy_connect() as conn:
                seen.append(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    # Warm the file so WAL is already set (see docstring) — this connection
    # does no DDL, so the bootstrap is still entirely the racing threads' work.
    with _connect(db):
        pass
    assert init_calls == []

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert len(init_calls) == 1  # bootstrap ran once, not once per thread
    assert seen == [0] * 8  # every thread saw the finished schema


def test_connect_survives_contended_wal_switch_on_a_new_db(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Opening a brand-new DB must not fail because someone holds a lock.

    SQLite refuses a contended journal_mode change with an immediate
    SQLITE_BUSY, ignoring busy_timeout — so this used to raise in
    milliseconds. The contended connection does NOT reach WAL; that is the
    accepted degradation, and it warns so a stuck DB is diagnosable.
    """
    db = tmp_path / "contended.db"
    holder = sqlite3.connect(db)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with caplog.at_level("WARNING", logger="knowledge._db"):
            # Opening must succeed. Reading is NOT asserted while the lock is
            # held — SQLite legitimately blocks readers then, which is
            # busy_timeout's business, not this function's.
            with _connect(db) as conn:
                holder.rollback()  # release, then confirm the conn is usable
                assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        assert any(
            "journal_mode=WAL contended" in r.message for r in caplog.records
        ), "the degradation must be logged, not swallowed silently"
    finally:
        holder.close()

    # Journal mode is persistent, so the next uncontended connection gets WAL.
    with _connect(db) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_ensure_wal_reraises_errors_that_are_not_lock_contention() -> None:
    """Only SQLITE_BUSY / SQLITE_LOCKED are tolerated. Any other
    OperationalError means something is genuinely wrong with the database and
    must reach the caller — including one carrying no `sqlite_errorcode` at
    all, which is what a non-sqlite3 caller would raise."""

    class _Boom:
        def execute(self, _sql: str) -> None:
            raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        _ensure_wal(_Boom())  # type: ignore[arg-type]


def test_ensure_wal_tolerates_a_real_busy_code() -> None:
    """The tolerated path keys off SQLite's stable error code, not message text."""

    class _Busy:
        def execute(self, _sql: str) -> None:
            exc = sqlite3.OperationalError("database is locked")
            exc.sqlite_errorcode = 5  # SQLITE_BUSY
            exc.sqlite_errorname = "SQLITE_BUSY"
            raise exc

    _ensure_wal(_Busy())  # type: ignore[arg-type]  # must not raise
