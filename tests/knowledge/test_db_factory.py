# tests/knowledge/test_db_factory.py
"""knowledge._db.make_lazy_connect — factory behaviour regression suite."""

import threading

from datetime import date
from pathlib import Path

from knowledge import store
from knowledge._db import _connect, get_user_version, set_user_version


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
    db = tmp_path / "raw_store_late_bind.db"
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
