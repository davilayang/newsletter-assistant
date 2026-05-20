import sqlite3

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.sessions_db


@contextmanager
def _connect(
    db_path: Path | None = None,
) -> Generator[sqlite3.Connection, None, None]:
    """Open a fresh per-call connection, yield it inside a transaction, then close.

    Using a new connection per call eliminates all shared-mutable-state races
    when multiple threads (NiceGUI run.io_bound / ThreadPoolExecutor) call store
    functions concurrently.  WAL mode means concurrent readers never block each
    other, and SQLite serialises writers at the file level.

    `db_path` resolves at call time so tests can `monkeypatch.setattr(module,
    "DB_PATH", ...)` without re-binding stale function defaults.
    """
    path = db_path if db_path is not None else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        with conn:  # commits on success, rolls back on exception
            yield conn
    finally:
        conn.close()
