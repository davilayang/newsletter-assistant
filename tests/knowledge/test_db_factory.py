# tests/knowledge/test_db_factory.py
"""knowledge._db.make_lazy_connect — factory behaviour regression suite."""

import threading

from datetime import date
from pathlib import Path

from knowledge import store
from knowledge._db import (
    _connect,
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
