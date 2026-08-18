"""Unit tests for `eval.merge_gates.run_effects.assertions.db_writes`."""

import sqlite3

from datetime import datetime, timezone
from pathlib import Path

import pytest

from eval.merge_gates.run_effects.assertions.db_writes import check_ended_at_populated


@pytest.fixture
def sessions_conn(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "sessions.db")
    conn.execute(
        "CREATE TABLE sessions ("
        "session_id TEXT PRIMARY KEY, "
        "started_at TIMESTAMP NOT NULL, "
        "ended_at TIMESTAMP"
        ")"
    )
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def test_ended_at_populated_red_when_null(sessions_conn):
    sessions_conn.execute(
        "INSERT INTO sessions (session_id, started_at, ended_at) VALUES (?, ?, NULL)",
        ("sess-1", _now()),
    )
    result = check_ended_at_populated(sessions_conn, "sess-1")
    assert result.passed is False
    assert "ended_at" in result.detail.lower()


def test_ended_at_populated_green_when_set(sessions_conn):
    sessions_conn.execute(
        "INSERT INTO sessions (session_id, started_at, ended_at) VALUES (?, ?, ?)",
        ("sess-1", _now(), _now()),
    )
    result = check_ended_at_populated(sessions_conn, "sess-1")
    assert result.passed is True


def test_ended_at_populated_red_when_session_missing(sessions_conn):
    result = check_ended_at_populated(sessions_conn, "missing-id")
    assert result.passed is False
