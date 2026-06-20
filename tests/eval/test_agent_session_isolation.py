"""Unit tests for `eval.agent_session.isolation`."""

import sqlite3

from pathlib import Path

from eval.agent_session.isolation import isolated_data_dir
from knowledge import _db, research_store, session_store, store
from knowledge.session_store import create_session


def test_isolated_data_dir_redirects_session_store_writes(tmp_path: Path):
    original_session_db = _db.DB_PATH

    with isolated_data_dir(tmp_path) as paths:
        assert paths.sessions_db == tmp_path / "sessions.db"
        assert _db.DB_PATH == paths.sessions_db

        create_session(session_id="iso-test")

        conn = sqlite3.connect(paths.sessions_db)
        row = conn.execute(
            "SELECT session_id FROM sessions WHERE session_id = ?", ("iso-test",)
        ).fetchone()
        assert row is not None
        conn.close()

    assert _db.DB_PATH == original_session_db


def test_isolated_data_dir_restores_paths_on_exception(tmp_path: Path):
    original_session_db = _db.DB_PATH
    original_raw_db = store.DB_PATH
    original_research_db = research_store.DB_PATH

    try:
        with isolated_data_dir(tmp_path):
            raise RuntimeError("boom")
    except RuntimeError:
        pass

    assert _db.DB_PATH == original_session_db
    assert store.DB_PATH == original_raw_db
    assert research_store.DB_PATH == original_research_db


def test_isolated_data_dir_creates_subdirectories(tmp_path: Path):
    with isolated_data_dir(tmp_path) as paths:
        assert paths.data.exists()
        assert paths.data == tmp_path
        create_session(session_id="touches-db")

    # First write must land inside the tmp dir, not the project's data/.
    assert (tmp_path / "sessions.db").exists()


def test_isolated_data_dir_each_invocation_yields_clean_db(tmp_path: Path):
    sub_a = tmp_path / "a"
    sub_b = tmp_path / "b"
    sub_a.mkdir()
    sub_b.mkdir()

    with isolated_data_dir(sub_a):
        create_session(session_id="from-a")

    with isolated_data_dir(sub_b):
        # b should not see a's session
        rows = session_store.get_recent_sessions(limit=10)
        assert all(r.session_id != "from-a" for r in rows)
