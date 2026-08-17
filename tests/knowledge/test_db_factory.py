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
    """8 threads racing the same fresh DB's first call must all succeed —
    the set+lock guard inside the factory must serialise DDL bootstrap."""
    db = tmp_path / "race.db"
    errors: list[str] = []

    def worker(i: int) -> None:
        try:
            store.upsert_newsletter(
                "medium",
                date(2026, 6, 18) if i % 2 == 0 else date(2026, 6, 19),
                f"T{i}",
                "b",
                db_path=db,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_connect_survives_contended_wal_switch_on_a_new_db(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Opening a brand-new DB must not fail just because someone holds a lock.

    `_connect` runs `PRAGMA journal_mode=WAL` on every connection. Switching a
    fresh file to WAL needs an exclusive lock, and SQLite refuses that with an
    immediate SQLITE_BUSY *without* consulting the busy handler — so the 5s
    busy_timeout does not help and the loser fails in milliseconds. Reproduced
    in production shape by concurrent first-touch of a new DB (several threads
    opening it at once); reproduced deterministically here by holding the lock.

    The contended connection does NOT end up in WAL — it runs in the file's
    existing rollback-journal mode, which is the accepted degradation, and it
    warns so a DB stuck that way is diagnosable. WAL arrives once an
    uncontended connection can take the lock.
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
