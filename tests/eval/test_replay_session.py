# tests/eval/test_replay_session.py
# Faithful-loader contract for `eval.session_replays.SessionReplay`.

import sqlite3

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_CREATE_SESSIONS_DB = """
CREATE TABLE sessions (
    session_id              TEXT PRIMARY KEY,
    started_at              TIMESTAMP NOT NULL,
    ended_at                TIMESTAMP,
    summary                 TEXT,
    main_agent_prompt_label TEXT
);
CREATE TABLE events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    timestamp     TEXT NOT NULL,
    type          TEXT NOT NULL,
    content       TEXT,
    tool_call_ref INTEGER,
    group_id      TEXT,
    agent         TEXT,
    UNIQUE(session_id, seq)
);
CREATE TABLE tool_calls (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          TEXT NOT NULL,
    tool_name           TEXT NOT NULL,
    arguments           TEXT,
    result              TEXT,
    is_error            INTEGER NOT NULL DEFAULT 0,
    timestamp           TEXT NOT NULL,
    provider_call_id    TEXT,
    content_id          TEXT,
    quality_flag        TEXT,
    triggering_event_id INTEGER
);
CREATE TABLE policy_log (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL,
    turn_index         INTEGER NOT NULL,
    intent             TEXT NOT NULL,
    opening_angle      TEXT NOT NULL,
    hook_anchor        TEXT,
    next_move_type     TEXT NOT NULL,
    topic_content_id   TEXT,
    profile_attr_count INTEGER NOT NULL,
    topic_prompt_label TEXT,
    timestamp          TEXT NOT NULL
);
CREATE TABLE profile_attrs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_subject      TEXT NOT NULL DEFAULT 'user',
    attribute         TEXT NOT NULL,
    value             TEXT NOT NULL,
    generated_at      TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    source_fact_ids   TEXT NOT NULL,
    valid_from        TIMESTAMP NOT NULL,
    valid_to          TIMESTAMP
);
"""

_CREATE_CORPUS_DB = """
CREATE TABLE topic_attrs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id        TEXT NOT NULL,
    attribute         TEXT NOT NULL,
    value             TEXT NOT NULL,
    generated_at      TIMESTAMP NOT NULL,
    generator_version TEXT NOT NULL,
    valid_from        TIMESTAMP NOT NULL,
    valid_to          TIMESTAMP
);
"""

SESSION_ID = "test-session-abc"
STARTED = "2026-05-20T10:00:00+00:00"
BEFORE = "2026-05-01T00:00:00+00:00"
AFTER = "2026-06-01T00:00:00+00:00"


def _seed(tmp_path: Path) -> tuple[Path, Path]:
    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "corpus.db"
    with sqlite3.connect(sdb) as con:
        con.executescript(_CREATE_SESSIONS_DB)
        con.execute(
            "INSERT INTO sessions (session_id, started_at, summary, "
            "main_agent_prompt_label) VALUES (?, ?, ?, ?)",
            (SESSION_ID, STARTED, "test session summary", "v2"),
        )
        ts = datetime(2026, 5, 20, 10, 0, 0, tzinfo=timezone.utc)
        # Three user turns interleaved with assistant replies.
        plan = [
            ("user", "first question"),
            ("assistant", "first answer part 1"),
            ("assistant", "first answer part 2"),
            ("user", "second question"),
            ("assistant", "second answer"),
            ("user", "third question"),
            ("assistant", "third answer"),
        ]
        for i, (role, content) in enumerate(plan):
            con.execute(
                "INSERT INTO events (session_id, seq, timestamp, type, content) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    SESSION_ID,
                    i + 1,
                    (ts + timedelta(seconds=i)).isoformat(),
                    f"{role}_msg",
                    content,
                ),
            )

        # policy_log — one row per user turn. Ordinal 0 + 2 have a topic_content_id.
        policies = [
            (0, "focus", "reduce", "the X mechanism", "drill_down", "medium:abc"),
            (1, "mechanism", "explain", None, "paraphrase_check", None),
            (2, "comparison", "compare", "the tension", "drill_down", "medium:def"),
        ]
        for turn_index, intent, angle, anchor, move, tcid in policies:
            con.execute(
                "INSERT INTO policy_log (session_id, turn_index, intent, "
                "opening_angle, hook_anchor, next_move_type, topic_content_id, "
                "profile_attr_count, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (SESSION_ID, turn_index, intent, angle, anchor, move, tcid, 3, STARTED),
            )

        # Three profile attrs valid at STARTED; one was retired before, one starts after.
        attrs = [
            ("role", "engineer", BEFORE, None),
            ("project", "kos", BEFORE, None),
            ("expertise", "python", BEFORE, None),
            ("retired", "old-value", BEFORE, STARTED),  # valid_to == start → excluded
            ("future", "later-value", AFTER, None),  # valid_from > start → excluded
        ]
        for attribute, value, vf, vt in attrs:
            con.execute(
                "INSERT INTO profile_attrs (user_subject, attribute, value, "
                "generated_at, generator_version, source_fact_ids, valid_from, "
                "valid_to) VALUES ('user', ?, ?, ?, 'test', '[]', ?, ?)",
                (attribute, value, vf, vf, vt),
            )

    with sqlite3.connect(rdb) as con:
        con.executescript(_CREATE_CORPUS_DB)
        topic_rows = [
            ("medium:abc", "title", "Article X"),
            ("medium:abc", "core_mechanism", "the X mechanism"),
            ("medium:def", "title", "Article Y"),
            ("medium:def", "main_tension", "the tension"),
        ]
        for cid, attribute, value in topic_rows:
            con.execute(
                "INSERT INTO topic_attrs (content_id, attribute, value, generated_at, "
                "generator_version, valid_from) VALUES (?, ?, ?, ?, 'test', ?)",
                (cid, attribute, value, STARTED, STARTED),
            )
    return sdb, rdb


@pytest.fixture
def replay(tmp_path: Path):
    from eval.session_replays import SessionReplay

    sdb, rdb = _seed(tmp_path)
    return SessionReplay(SESSION_ID, sessions_db_path=sdb, corpus_db_path=rdb)


def test_metadata_missing_session_raises(tmp_path: Path) -> None:
    from eval.session_replays import SessionReplay

    sdb, rdb = _seed(tmp_path)
    r = SessionReplay("does-not-exist", sessions_db_path=sdb, corpus_db_path=rdb)
    with pytest.raises(LookupError, match="does-not-exist"):
        r.metadata()


def test_turns_joins_policy_log_by_ordinal(replay) -> None:
    turns = replay.turns()
    assert turns[0].intent == "focus"
    assert turns[0].policy.opening_angle == "reduce"
    assert turns[0].policy.next_move_type == "drill_down"
    assert turns[0].policy.hook_anchor == "the X mechanism"
    assert turns[0].policy.topic_content_id == "medium:abc"

    assert turns[1].intent == "mechanism"
    assert turns[1].policy.hook_anchor == ""  # NULL → ""
    assert turns[1].policy.topic_content_id is None


def test_turns_populates_topic_card_when_content_id_set(replay) -> None:
    turns = replay.turns()
    assert turns[0].topic_card == {
        "title": "Article X",
        "core_mechanism": "the X mechanism",
    }
    assert turns[1].topic_card == {}  # no topic_content_id
    assert turns[2].topic_card == {
        "title": "Article Y",
        "main_tension": "the tension",
    }


def test_turns_loads_point_in_time_profile_card(replay) -> None:
    turns = replay.turns()
    expected = {"role": "engineer", "project": "kos", "expertise": "python"}
    for t in turns:
        assert (
            t.profile_card == expected
        ), f"turn {t.ordinal} profile drifted from point-in-time snapshot"


def test_turns_joins_recorded_assistant_response_between_user_turns(replay) -> None:
    turns = replay.turns()
    assert turns[0].recorded_response == "first answer part 1\n\nfirst answer part 2"
    assert turns[1].recorded_response == "second answer"
    assert turns[2].recorded_response == "third answer"


# ── Prompt-label guard rail (anchor decision path §2.1) ──────────────────────


def test_effective_prompt_label_returns_recorded_label_when_set(replay) -> None:
    """When the session carries a label, that label is returned unchanged."""
    assert replay.effective_prompt_label() == "v2"


def test_effective_prompt_label_defaults_to_v1_with_warning_when_null(
    tmp_path: Path, caplog
) -> None:
    """Pre-PR-#311 sessions have NULL main_agent_prompt_label.

    Replay should default to v1 (the first labelled prompt — historically
    faithful for unlabeled sessions) AND emit a warning so the notebook
    author sees what's happening.
    """
    import logging

    from eval.session_replays import SessionReplay

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "corpus.db"
    with sqlite3.connect(sdb) as con:
        con.executescript(_CREATE_SESSIONS_DB)
        con.execute(
            "INSERT INTO sessions (session_id, started_at, summary, "
            "main_agent_prompt_label) VALUES (?, ?, ?, NULL)",
            ("unlabeled-session", STARTED, "pre-#311 session"),
        )
    with sqlite3.connect(rdb) as con:
        con.executescript(_CREATE_CORPUS_DB)

    replay = SessionReplay(
        "unlabeled-session", sessions_db_path=sdb, corpus_db_path=rdb
    )

    with caplog.at_level(logging.WARNING, logger="eval.session_replays.session"):
        label = replay.effective_prompt_label()

    assert label == "v1"
    assert any(
        "main_agent_prompt_label" in r.message and "v1" in r.message
        for r in caplog.records
    )


def test_profile_card_at_reads_user_model_db_when_present(tmp_path):
    """Post-Phase-2 layout: profile_attrs lives in user_model.db; replay must
    read it from there (sessions.db no longer has the table)."""
    from eval.session_replays import SessionReplay

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "corpus.db"
    udb = tmp_path / "user_model.db"
    with sqlite3.connect(sdb) as con:
        con.executescript(
            _CREATE_SESSIONS_DB.replace(
                "CREATE TABLE profile_attrs", "CREATE TABLE _unused_profile_attrs"
            )
        )
        con.execute(
            "INSERT INTO sessions (session_id, started_at, main_agent_prompt_label) "
            "VALUES (?, ?, 'v6')",
            (SESSION_ID, STARTED),
        )
    with sqlite3.connect(rdb) as con:
        con.executescript(_CREATE_CORPUS_DB)
    with sqlite3.connect(udb) as con:
        con.executescript(
            """
            CREATE TABLE profile_attrs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_subject TEXT NOT NULL DEFAULT 'user', attribute TEXT NOT NULL,
                value TEXT NOT NULL, generated_at TIMESTAMP NOT NULL,
                generator_version TEXT NOT NULL, source_fact_ids TEXT NOT NULL,
                valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP
            );
            """
        )
        con.execute(
            "INSERT INTO profile_attrs (user_subject, attribute, value, generated_at, "
            "generator_version, source_fact_ids, valid_from) "
            "VALUES ('user', 'role', 'engineer', ?, 'test', '[]', ?)",
            (BEFORE, BEFORE),
        )
    replay = SessionReplay(
        SESSION_ID,
        sessions_db_path=sdb,
        corpus_db_path=rdb,
        user_model_db_path=udb,
    )
    assert replay.profile_card_at(STARTED) == {"role": "engineer"}
