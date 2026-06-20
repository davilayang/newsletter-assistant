"""Unit tests for `eval.agent_session.assertions.db_writes`."""

import sqlite3

from datetime import datetime, timezone
from pathlib import Path

import pytest

from eval.agent_session.assertions.db_writes import (
    check_ended_at_populated,
    check_topic_attrs_populated_for_content,
)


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


@pytest.fixture
def raw_store_conn(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "raw_store.db")
    conn.execute(
        "CREATE TABLE topic_attrs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "content_id TEXT NOT NULL, "
        "attribute TEXT NOT NULL, "
        "value TEXT NOT NULL, "
        "generated_at TIMESTAMP NOT NULL, "
        "generator_version TEXT NOT NULL, "
        "valid_from TIMESTAMP NOT NULL, "
        "valid_to TIMESTAMP"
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


def test_topic_attrs_populated_red_when_no_rows(raw_store_conn):
    result = check_topic_attrs_populated_for_content(raw_store_conn, "content-1")
    assert result.passed is False


def test_topic_attrs_populated_green_when_current_row_present(raw_store_conn):
    raw_store_conn.execute(
        "INSERT INTO topic_attrs "
        "(content_id, attribute, value, generated_at, generator_version, valid_from, valid_to) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        ("content-1", "core_idea", "an idea", _now(), "v1", _now()),
    )
    result = check_topic_attrs_populated_for_content(raw_store_conn, "content-1")
    assert result.passed is True


def test_topic_attrs_populated_red_when_only_expired_rows(raw_store_conn):
    raw_store_conn.execute(
        "INSERT INTO topic_attrs "
        "(content_id, attribute, value, generated_at, generator_version, valid_from, valid_to) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("content-1", "core_idea", "old", _now(), "v1", _now(), _now()),
    )
    result = check_topic_attrs_populated_for_content(raw_store_conn, "content-1")
    assert result.passed is False
