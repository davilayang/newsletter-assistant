"""Tests for scripts/check_frontdoor_health.py — substrate-health metric checks.

Each metric has breach + clean fixtures. Schema DDL is inlined (minimal subset
of session_store.py / store.py) so tests stay decoupled from package internals
— only column shape is shared.
"""

import importlib.util
import sqlite3
import sys

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "check_frontdoor_health.py"
_spec = importlib.util.spec_from_file_location("check_frontdoor_health", SCRIPT_PATH)
assert _spec and _spec.loader
cfh = importlib.util.module_from_spec(_spec)
sys.modules["check_frontdoor_health"] = cfh
_spec.loader.exec_module(cfh)


# ── Schema DDL (minimal subset) ──────────────────────────────────────────────

_DDL_RAW_STORE = """
CREATE TABLE contents (
    content_id TEXT PRIMARY KEY,
    source_key TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    last_accessed_at TIMESTAMP NOT NULL,
    stored_at TIMESTAMP NOT NULL
);
CREATE TABLE topic_attrs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id TEXT NOT NULL,
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    generated_at TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    valid_from TIMESTAMP NOT NULL,
    valid_to TIMESTAMP
);
"""


def _iso(dt: datetime) -> str:
    return dt.replace(tzinfo=timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(tz=timezone.utc).replace(tzinfo=None)


@pytest.fixture
def raw_store_conn(tmp_path: Path) -> sqlite3.Connection:
    db = tmp_path / "raw_store.db"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.executescript(_DDL_RAW_STORE)
    return conn


# ── Metric 1: Topic Card freshness (pipeline-era denominator) ────────────────


def test_topic_freshness_breach(raw_store_conn: sqlite3.Connection) -> None:
    """10 in-window contents, only 2 have an *active* topic_attrs → 20% coverage."""
    now = _now()
    for i in range(10):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (
                f"c{i}",
                "medium",
                _iso(now - timedelta(hours=i)),
                _iso(now - timedelta(days=10)),
            ),
        )
    for i in range(2):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"c{i}", "core_idea", "real value", _iso(now), "v4", _iso(now)),
        )
    result = cfh.metric_topic_freshness(raw_store_conn)
    assert result.status == cfh.Status.BREACH
    assert result.value is not None and result.value < 75


def test_topic_freshness_clean(raw_store_conn: sqlite3.Connection) -> None:
    """9 of 10 covered → 90% within pipeline era."""
    now = _now()
    for i in range(10):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (
                f"c{i}",
                "medium",
                _iso(now - timedelta(hours=i)),
                _iso(now - timedelta(days=10)),
            ),
        )
    for i in range(9):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"c{i}", "core_idea", "real value", _iso(now), "v4", _iso(now)),
        )
    result = cfh.metric_topic_freshness(raw_store_conn)
    assert result.status == cfh.Status.OK


def test_topic_freshness_ignores_pre_pipeline_content(
    raw_store_conn: sqlite3.Connection,
) -> None:
    """Pre-pipeline-era contents (stored >90d ago) are excluded from denominator."""
    now = _now()
    # 5 fresh (in pipeline era), all covered
    for i in range(5):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (
                f"new{i}",
                "medium",
                _iso(now - timedelta(hours=i)),
                _iso(now - timedelta(days=5)),
            ),
        )
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"new{i}", "core_idea", "real value", _iso(now), "v4", _iso(now)),
        )
    # 50 ancient (pre-pipeline era), none covered — should be ignored
    for i in range(50):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (
                f"old{i}",
                "medium",
                _iso(now - timedelta(hours=i)),
                _iso(now - timedelta(days=200)),
            ),
        )
    result = cfh.metric_topic_freshness(raw_store_conn)
    assert result.status == cfh.Status.OK


def test_topic_freshness_ignores_soft_deleted_topic_attrs(
    raw_store_conn: sqlite3.Connection,
) -> None:
    """Topic_attrs rows with valid_to set do not count toward coverage."""
    now = _now()
    for i in range(10):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (
                f"c{i}",
                "medium",
                _iso(now - timedelta(hours=i)),
                _iso(now - timedelta(days=5)),
            ),
        )
    # All have a topic_attrs row, but all are soft-deleted (valid_to set)
    for i in range(10):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from, valid_to) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                f"c{i}",
                "core_idea",
                "real value",
                _iso(now),
                "v4",
                _iso(now),
                _iso(now),
            ),
        )
    result = cfh.metric_topic_freshness(raw_store_conn)
    assert result.status == cfh.Status.BREACH


# ── Metric 3: Topic Card quality (empty-injection detection) ─────────────────


def test_topic_card_quality_breach(raw_store_conn: sqlite3.Connection) -> None:
    """30% of active topic_attrs rows have empty/short values."""
    now = _now()
    raw_store_conn.execute(
        "INSERT INTO contents (content_id, source_key, last_accessed_at, "
        "stored_at) VALUES (?, ?, ?, ?)",
        ("c0", "medium", _iso(now), _iso(now)),
    )
    # 7 good rows
    for i in range(7):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "c0",
                f"attr{i}",
                "a real meaningful value here",
                _iso(now),
                "v4",
                _iso(now),
            ),
        )
    # 3 bad rows (empty / N/A / whitespace)
    for value in ("", "N/A", "  "):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("c0", f"bad{value}", value, _iso(now), "v4", _iso(now)),
        )
    result = cfh.metric_topic_card_quality(raw_store_conn)
    assert result.status == cfh.Status.BREACH
    assert result.value is not None and result.value > 5


def test_topic_card_quality_clean(raw_store_conn: sqlite3.Connection) -> None:
    """All active topic_attrs rows have substantive values."""
    now = _now()
    raw_store_conn.execute(
        "INSERT INTO contents (content_id, source_key, last_accessed_at, "
        "stored_at) VALUES (?, ?, ?, ?)",
        ("c0", "medium", _iso(now), _iso(now)),
    )
    for i in range(20):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "c0",
                f"attr{i}",
                "a real meaningful value here",
                _iso(now),
                "v4",
                _iso(now),
            ),
        )
    result = cfh.metric_topic_card_quality(raw_store_conn)
    assert result.status == cfh.Status.OK


# ── main() exit codes ────────────────────────────────────────────────────────


def test_main_exits_2_on_breach(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One breach → exit 2."""
    raw_store_db = tmp_path / "raw_store.db"
    conn = sqlite3.connect(raw_store_db)
    conn.executescript(_DDL_RAW_STORE)

    # 20 active topic_attrs, all short-value → topic_card_quality BREACH.
    now = _now()
    conn.execute(
        "INSERT INTO contents (content_id, source_key, last_accessed_at, "
        "stored_at) VALUES (?, ?, ?, ?)",
        ("c0", "medium", _iso(now), _iso(now)),
    )
    for i in range(20):
        conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("c0", f"attr{i}", "x", _iso(now), "v4", _iso(now)),
        )
    conn.commit()
    conn.close()

    monkeypatch.setattr(cfh, "_raw_store_db_path", lambda: raw_store_db)

    exit_code = cfh.main()
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "BREACH" in captured.out


def test_main_exits_0_on_clean(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """No data anywhere → all metrics OK (skip-guards) → exit 0."""
    raw_store_db = tmp_path / "raw_store.db"
    sqlite3.connect(raw_store_db).executescript(_DDL_RAW_STORE)

    monkeypatch.setattr(cfh, "_raw_store_db_path", lambda: raw_store_db)

    exit_code = cfh.main()
    assert exit_code == 0
