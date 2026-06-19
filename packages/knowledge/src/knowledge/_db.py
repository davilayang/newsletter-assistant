import json
import sqlite3
import threading

from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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


def make_lazy_connect(
    *,
    ddl: str,
    default_db_path: Path | Callable[[], Path],
    migrations: list[list[str]] | None = None,
) -> Callable[..., Any]:
    """Factory: returns a `(db_path=None) -> ctxmgr` that wraps `_connect` with
    lazy DDL initialisation guarded by a per-factory set+lock.

    `ddl` is run once per DB file (via `executescript`). `migrations` is a list
    of ALTER-TABLE statement lists run AFTER the DDL; each statement is wrapped
    in a try/except that swallows `sqlite3.OperationalError` (matching the
    "column already exists" idempotency pattern used across the project).

    `default_db_path` may be a `Path` (captured at factory-call time) or a
    `Callable[[], Path]` looked up at every call. Per-store modules that want
    monkeypatchable `DB_PATH` should pass `lambda: DB_PATH` — the lambda's
    free variable resolves against the current module attribute on each call.
    """
    initialised: set[Path] = set()
    lock = threading.Lock()

    @contextmanager
    def lazy_connect(
        db_path: Path | None = None,
    ) -> Generator[sqlite3.Connection, None, None]:
        if db_path is not None:
            path = db_path
        elif callable(default_db_path):
            path = default_db_path()
        else:
            path = default_db_path
        with _connect(path) as conn:
            with lock:
                if path not in initialised:
                    conn.executescript(ddl)
                    for stmts in migrations or []:
                        for stmt in stmts:
                            try:
                                conn.execute(stmt)
                            except sqlite3.OperationalError:
                                pass  # column already exists / idempotent
                    initialised.add(path)
            yield conn

    return lazy_connect


def now_iso() -> str:
    """ISO 8601 UTC timestamp string — matches the project's persisted-timestamp shape."""
    return datetime.now(tz=timezone.utc).isoformat()


def parse_iso(s: str | None) -> datetime | None:
    """Parse an ISO 8601 timestamp string; `None` passes through."""
    return datetime.fromisoformat(s) if s else None


def json_encode_optional(x: Any) -> str | None:
    """`json.dumps(x)` when `x is not None`; otherwise `None` (for nullable TEXT-JSON columns)."""
    return json.dumps(x) if x is not None else None


def json_decode_optional(s: str | None) -> Any:
    """`json.loads(s)` when `s` is truthy; otherwise `None`."""
    return json.loads(s) if s else None
