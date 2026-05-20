"""Tests for scripts/check_frontdoor_health.py — substrate-health metric checks.

Each metric has two tests: one breach fixture, one clean fixture. Schema DDL
is inlined (minimal subset of session_store.py / store.py) so tests stay
decoupled from package internals — only column shape is shared.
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

_DDL_SESSIONS = """
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    started_at TIMESTAMP NOT NULL
);
CREATE TABLE facts_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id INTEGER,
    action TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    changed_by TEXT NOT NULL DEFAULT 'user'
);
CREATE TABLE profile_attrs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_subject TEXT NOT NULL DEFAULT 'user',
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    generated_at TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    source_fact_ids TEXT NOT NULL,
    valid_from TIMESTAMP NOT NULL,
    valid_to TIMESTAMP
);
CREATE TABLE policy_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn_index INTEGER NOT NULL,
    intent TEXT NOT NULL,
    opening_angle TEXT NOT NULL,
    hook_anchor TEXT,
    next_move_type TEXT NOT NULL,
    topic_content_id TEXT,
    profile_attr_count INTEGER NOT NULL,
    timestamp TEXT NOT NULL
);
"""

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
def sessions_conn(tmp_path: Path) -> sqlite3.Connection:
    db = tmp_path / "sessions.db"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.executescript(_DDL_SESSIONS)
    conn.execute(
        "INSERT INTO sessions (session_id, started_at) VALUES (?, ?)",
        ("s1", _iso(_now())),
    )
    return conn


@pytest.fixture
def raw_store_conn(tmp_path: Path) -> sqlite3.Connection:
    db = tmp_path / "raw_store.db"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.executescript(_DDL_RAW_STORE)
    return conn


# ── Metric 1: Profile Card regen lag ────────────────────────────────────────


def test_profile_regen_lag_breach(sessions_conn: sqlite3.Connection) -> None:
    """Fact changes happened >5 min ago with no profile regen since."""
    now = _now()
    # 30 fact changes, all 10 minutes ago, no profile_attrs ever generated
    for i in range(30):
        sessions_conn.execute(
            "INSERT INTO facts_history (action, changed_at) VALUES (?, ?)",
            ("set", _iso(now - timedelta(minutes=10))),
        )
    result = cfh.metric_profile_regen_lag(sessions_conn)
    assert result.status == cfh.Status.BREACH
    assert result.value is not None and result.value > 300


def test_profile_regen_lag_clean(sessions_conn: sqlite3.Connection) -> None:
    """Each fact change is followed by a profile regen within 30 seconds."""
    now = _now()
    for i in range(30):
        change_t = now - timedelta(hours=1, minutes=i)
        regen_t = change_t + timedelta(seconds=20)
        sessions_conn.execute(
            "INSERT INTO facts_history (action, changed_at) VALUES (?, ?)",
            ("set", _iso(change_t)),
        )
        sessions_conn.execute(
            "INSERT INTO profile_attrs "
            "(attribute, value, generated_at, generator_version, "
            " source_fact_ids, valid_from) VALUES (?, ?, ?, ?, ?, ?)",
            ("role", "engineer", _iso(regen_t), "v1", "[]", _iso(regen_t)),
        )
    result = cfh.metric_profile_regen_lag(sessions_conn)
    assert result.status == cfh.Status.OK


# ── Metric 2: Topic Card freshness ───────────────────────────────────────────


def test_topic_freshness_breach(raw_store_conn: sqlite3.Connection) -> None:
    """10 recently-accessed contents, only 2 have any topic_attrs (20% coverage)."""
    now = _now()
    for i in range(10):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (f"c{i}", "medium", _iso(now - timedelta(hours=i)), _iso(now)),
        )
    for i in range(2):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"c{i}", "core_idea", "x", _iso(now), "v4", _iso(now)),
        )
    result = cfh.metric_topic_freshness(raw_store_conn)
    assert result.status == cfh.Status.BREACH
    assert result.value is not None and result.value < 80


def test_topic_freshness_clean(raw_store_conn: sqlite3.Connection) -> None:
    """10 recently-accessed contents, 9 have topic_attrs (90% coverage)."""
    now = _now()
    for i in range(10):
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (f"c{i}", "medium", _iso(now - timedelta(hours=i)), _iso(now)),
        )
    for i in range(9):
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"c{i}", "core_idea", "x", _iso(now), "v4", _iso(now)),
        )
    result = cfh.metric_topic_freshness(raw_store_conn)
    assert result.status == cfh.Status.OK


# ── Metric 3: Topic Card vocab currency ──────────────────────────────────────


def test_topic_vocab_currency_breach(raw_store_conn: sqlite3.Connection) -> None:
    """50% v3 + 50% v4 — current version's share is below 70%."""
    now = _now()
    for i in range(10):
        cid = f"c{i}"
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (cid, "medium", _iso(now), _iso(now)),
        )
        # v4 is "newer" (generated_at later); v3 older
        version = "v4" if i < 5 else "v3"
        gen_t = now - timedelta(days=1 if version == "v4" else 30)
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (cid, "core_idea", "x", _iso(gen_t), version, _iso(gen_t)),
        )
    result = cfh.metric_topic_vocab_currency(raw_store_conn)
    assert result.status == cfh.Status.BREACH


def test_topic_vocab_currency_clean(raw_store_conn: sqlite3.Connection) -> None:
    """90% v4 + 10% v3 — current version dominates."""
    now = _now()
    for i in range(10):
        cid = f"c{i}"
        raw_store_conn.execute(
            "INSERT INTO contents (content_id, source_key, last_accessed_at, "
            "stored_at) VALUES (?, ?, ?, ?)",
            (cid, "medium", _iso(now), _iso(now)),
        )
        version = "v4" if i < 9 else "v3"
        gen_t = now - timedelta(days=1 if version == "v4" else 30)
        raw_store_conn.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, "
            "generated_at, generator_version, valid_from) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (cid, "core_idea", "x", _iso(gen_t), version, _iso(gen_t)),
        )
    result = cfh.metric_topic_vocab_currency(raw_store_conn)
    assert result.status == cfh.Status.OK


# ── Metric 4: Policy intent diversity ────────────────────────────────────────


def test_policy_intent_diversity_breach(sessions_conn: sqlite3.Connection) -> None:
    """80 of last 100 turns are 'mechanism' — collapsed distribution."""
    now = _now()
    intents = (["mechanism"] * 80) + (["applicability"] * 10) + (["focus"] * 10)
    for i, intent in enumerate(intents):
        sessions_conn.execute(
            "INSERT INTO policy_log (session_id, turn_index, intent, "
            "opening_angle, next_move_type, profile_attr_count, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s1", i, intent, "explain", "ask_back", 3, _iso(now)),
        )
    result = cfh.metric_policy_intent_diversity(sessions_conn)
    assert result.status == cfh.Status.BREACH
    assert result.value is not None and result.value > 60


def test_policy_intent_diversity_clean(sessions_conn: sqlite3.Connection) -> None:
    """Even spread across 6 intents — no single one dominates."""
    now = _now()
    six = [
        "mechanism",
        "applicability",
        "focus",
        "comparison",
        "critique",
        "connection",
    ]
    for i in range(96):
        sessions_conn.execute(
            "INSERT INTO policy_log (session_id, turn_index, intent, "
            "opening_angle, next_move_type, profile_attr_count, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s1", i, six[i % 6], "explain", "ask_back", 3, _iso(now)),
        )
    result = cfh.metric_policy_intent_diversity(sessions_conn)
    assert result.status == cfh.Status.OK


# ── main() exit codes ────────────────────────────────────────────────────────


def test_main_exits_2_on_breach(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One breach → exit 2."""
    sessions_db = tmp_path / "sessions.db"
    raw_store_db = tmp_path / "raw_store.db"
    sqlite3.connect(sessions_db).executescript(_DDL_SESSIONS)
    sqlite3.connect(raw_store_db).executescript(_DDL_RAW_STORE)

    # Seed policy_log with collapse (intent_diversity breach)
    conn = sqlite3.connect(sessions_db)
    conn.execute(
        "INSERT INTO sessions (session_id, started_at) VALUES (?, ?)",
        ("s1", _iso(_now())),
    )
    for i in range(100):
        conn.execute(
            "INSERT INTO policy_log (session_id, turn_index, intent, "
            "opening_angle, next_move_type, profile_attr_count, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s1", i, "mechanism", "explain", "ask_back", 3, _iso(_now())),
        )
    conn.commit()
    conn.close()

    monkeypatch.setattr(cfh, "_sessions_db_path", lambda: sessions_db)
    monkeypatch.setattr(cfh, "_raw_store_db_path", lambda: raw_store_db)

    exit_code = cfh.main()
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "BREACH" in captured.out


def test_main_exits_0_on_clean(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """No data anywhere → all metrics OK → exit 0."""
    sessions_db = tmp_path / "sessions.db"
    raw_store_db = tmp_path / "raw_store.db"
    sqlite3.connect(sessions_db).executescript(_DDL_SESSIONS)
    sqlite3.connect(raw_store_db).executescript(_DDL_RAW_STORE)

    monkeypatch.setattr(cfh, "_sessions_db_path", lambda: sessions_db)
    monkeypatch.setattr(cfh, "_raw_store_db_path", lambda: raw_store_db)

    exit_code = cfh.main()
    assert exit_code == 0
