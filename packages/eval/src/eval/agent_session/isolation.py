"""Per-fixture tmp-`DATA_DIR` isolation.

Swaps the module-level `DB_PATH` bindings in `knowledge._db`,
`knowledge.store`, and `knowledge.research_store` to point at fresh
SQLite files inside a tmp directory. Each store lazily initialises its
schema on first connect, so no explicit bootstrap call is needed.

Context-manager shape — `with isolated_data_dir(tmp_path) as paths: ...`
— restores the prior bindings on exit, including exceptional exit.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Generator

from knowledge import _db, research_store, session_store, store, user_store


@dataclass
class IsolatedPaths:
    data: Path
    sessions_db: Path
    raw_store_db: Path
    research_db: Path


@contextmanager
def isolated_data_dir(tmp_dir: Path) -> Generator[IsolatedPaths, None, None]:
    tmp_dir.mkdir(parents=True, exist_ok=True)

    paths = IsolatedPaths(
        data=tmp_dir,
        sessions_db=tmp_dir / "sessions.db",
        raw_store_db=tmp_dir / "raw_store.db",
        research_db=tmp_dir / "research.db",
    )

    originals = {
        _db: _db.DB_PATH,
        session_store: session_store.DB_PATH,
        user_store: user_store.DB_PATH,
        store: store.DB_PATH,
        research_store: research_store.DB_PATH,
    }

    _db.DB_PATH = paths.sessions_db
    session_store.DB_PATH = paths.sessions_db
    user_store.DB_PATH = paths.sessions_db
    store.DB_PATH = paths.raw_store_db
    research_store.DB_PATH = paths.research_db

    try:
        yield paths
    finally:
        for module, original in originals.items():
            module.DB_PATH = original
