import json
import logging
import sqlite3
import threading

from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import settings

DB_PATH: Path = settings.paths.sessions_db

logger = logging.getLogger(__name__)

# SQLite result codes — matched by code because message wording is not stable.
_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6

_SCHEMA_DIR = Path(__file__).parent / "schema"


def load_schema(name: str) -> str:
    """DDL text of `knowledge/schema/<name>.sql` — the tracked schema source of truth."""
    return (_SCHEMA_DIR / f"{name}.sql").read_text(encoding="utf-8")


def _ensure_wal(conn: sqlite3.Connection) -> None:
    """Put the connection's database into WAL mode, tolerating contention.

    Switching journal mode needs an exclusive lock, and SQLite answers a
    failure to get it with an immediate SQLITE_BUSY *without* consulting the
    busy handler — so `busy_timeout` gives no protection and the losing caller
    raises `database is locked` in milliseconds. That only bites on a
    brand-new file (an existing DB is already WAL, and re-declaring it is a
    no-op that takes no exclusive lock), but "several callers open a new DB at
    once" is a real path: first deploy, a fresh volume, a newly added DB, and
    concurrent tests.

    Failing to switch is preferable to crashing: this connection then runs in
    whatever mode the file already has — correct, but if that is
    rollback-journal it serialises readers against writers, losing the
    concurrent-reader property `_connect`'s callers assume. That is why this
    logs at warning rather than swallowing quietly. It is also transient:
    journal mode is persistent, so the next uncontended connection sets WAL for
    everyone.

    The mode is deliberately NOT read back to confirm — reading it needs the
    same lock that just refused us, so the check would raise the very error
    being handled.

    Matches on SQLite's error *code*, not on message text: `sqlite_errorcode`
    is stable, message wording is not.
    """
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
    except sqlite3.OperationalError as exc:
        # getattr: the attribute exists on errors sqlite3 itself raises, but an
        # OperationalError constructed anywhere else has no code to inspect.
        if getattr(exc, "sqlite_errorcode", None) not in (
            _SQLITE_BUSY,
            _SQLITE_LOCKED,
        ):
            raise
        logger.warning(
            "journal_mode=WAL contended (%s); continuing in the file's existing "
            "mode. If this DB is new it stays rollback-journal until an "
            "uncontended connection switches it, and readers will serialise "
            "against writers until then.",
            getattr(exc, "sqlite_errorname", "SQLITE_BUSY"),
        )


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
    _ensure_wal(conn)
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        with conn:  # commits on success, rolls back on exception
            yield conn
    finally:
        conn.close()


def _resolve_default(default_db_path: Path | Callable[[], Path]) -> Path:
    return default_db_path() if callable(default_db_path) else default_db_path


def _apply_migrations(
    conn: sqlite3.Connection, migrations: list[list[str]] | None
) -> None:
    """Run ALTER-TABLE chains; swallow `column already exists` per project idiom."""
    for stmts in migrations or []:
        for stmt in stmts:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass


def make_lazy_connect(
    *,
    ddl: str,
    default_db_path: Path | Callable[[], Path],
    migrations: list[list[str]] | None = None,
    post_init: Callable[[sqlite3.Connection], None] | None = None,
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

    `post_init` runs once per DB file after DDL + migrations — the hook for
    `user_version`-gated data migrations (check version, rewrite, stamp).
    NOT atomic with the DDL: `executescript` commits implicitly first, so a
    crash between DDL and post_init leaves the version stamp unset and the
    hook simply re-runs on the next connect — post_init bodies must be
    idempotent (the rewrite+stamp pair itself commits as one transaction).
    """
    initialised: set[Path] = set()
    lock = threading.Lock()

    def _ensure_init(conn: sqlite3.Connection, path: Path) -> None:
        with lock:
            if path in initialised:
                return
            conn.executescript(ddl)
            _apply_migrations(conn, migrations)
            if post_init is not None:
                post_init(conn)
            initialised.add(path)

    @contextmanager
    def lazy_connect(
        db_path: Path | None = None,
    ) -> Generator[sqlite3.Connection, None, None]:
        path = db_path if db_path is not None else _resolve_default(default_db_path)
        with _connect(path) as conn:
            _ensure_init(conn, path)
            yield conn

    return lazy_connect


def get_user_version(conn: sqlite3.Connection) -> int:
    """Schema version of this DB file (`PRAGMA user_version`); 0 = pre-migration baseline."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def set_user_version(conn: sqlite3.Connection, version: int) -> None:
    """Stamp the DB file's schema version — call at the end of a migration phase."""
    conn.execute(f"PRAGMA user_version = {int(version)}")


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
