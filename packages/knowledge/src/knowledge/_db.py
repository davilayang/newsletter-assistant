# src/knowledge/_db.py
# Shared sqlite3 connection helper for the modules that talk to data/sessions.db.
#
# Owned-by-no-one infrastructure: `session_store` (per-session audit) and
# `user_store` (user-level facts + profile) both write to the same DB file and
# need the same WAL/FK pragmas. Each module manages its own DDL — this helper
# only opens the connection.

import sqlite3

from contextlib import contextmanager
from pathlib import Path

from core.config import settings

DB_PATH: Path = settings.paths.sessions_db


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
    try:
        with conn:  # commits on success, rolls back on exception
            yield conn
    finally:
        conn.close()
