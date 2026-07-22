"""Unit tests for `eval.merge_gates.agent_session.loader`."""

from pathlib import Path

import pytest

from eval.merge_gates.agent_session.loader import (
    fixture_ids,
    load_fixtures,
    resolve_recorded_result,
)


def test_load_fixtures_picks_up_yaml_files(tmp_path: Path):
    (tmp_path / "alpha.yaml").write_text(
        "- name: alpha_case\n" "  turns:\n" "    - role: user\n" "      content: 'hi'\n"
    )
    (tmp_path / "beta.yaml").write_text(
        "- name: beta_case\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hello'\n"
    )
    fixtures = load_fixtures(tmp_path)
    assert {f["name"] for f in fixtures} == {"alpha_case", "beta_case"}


def test_load_fixtures_uses_default_dir_when_none():
    fixtures = load_fixtures()
    assert isinstance(fixtures, list)


def test_fixture_ids_returns_names_in_order():
    fixtures = [{"name": "a"}, {"name": "b"}]
    assert fixture_ids(fixtures) == ["a", "b"]


def test_resolve_recorded_result_returns_output_for_matching_caller(tmp_path: Path):
    db = tmp_path / "sessions.db"
    _seed_core_llm_calls(
        db,
        [
            ("sess-1", "ask_about_content", "first answer"),
            ("sess-1", "ask_about_content", "second answer"),
            ("sess-1", "extract_content", "extraction output"),
        ],
    )
    out = resolve_recorded_result(
        tool_name="ask_about_content",
        session_id="sess-1",
        turn_ordinal=2,
        db_path=db,
    )
    assert out == "second answer"


def test_resolve_recorded_result_raises_when_turn_ordinal_out_of_range(tmp_path: Path):
    db = tmp_path / "sessions.db"
    _seed_core_llm_calls(db, [("sess-1", "ask_about_content", "only call")])
    with pytest.raises(ValueError) as exc:
        resolve_recorded_result(
            tool_name="ask_about_content",
            session_id="sess-1",
            turn_ordinal=5,
            db_path=db,
        )
    assert "turn_ordinal" in str(exc.value)


def test_resolve_recorded_result_raises_when_caller_missing(tmp_path: Path):
    db = tmp_path / "sessions.db"
    _seed_core_llm_calls(db, [("sess-1", "ask_about_content", "only call")])
    with pytest.raises(ValueError):
        resolve_recorded_result(
            tool_name="extract_content",
            session_id="sess-1",
            turn_ordinal=1,
            db_path=db,
        )


def _seed_core_llm_calls(db_path: Path, rows: list[tuple[str, str, str]]) -> None:
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions "
        "(session_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS core_llm_calls ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "session_id TEXT NOT NULL, "
        "caller_name TEXT NOT NULL, "
        "instruction TEXT, content TEXT NOT NULL, output TEXT NOT NULL, "
        "schema_name TEXT, prompt_label TEXT, "
        "model_label TEXT NOT NULL, is_fallback INTEGER NOT NULL DEFAULT 0, "
        "duration_ms REAL, input_tokens INTEGER, output_tokens INTEGER, "
        "cached_tokens INTEGER, generation_hash TEXT, timestamp TEXT NOT NULL"
        ")"
    )
    seen: set[str] = set()
    for sid, caller, output in rows:
        if sid not in seen:
            conn.execute(
                "INSERT INTO sessions (session_id, started_at) VALUES (?, ?)",
                (sid, "2026-06-21T00:00:00Z"),
            )
            seen.add(sid)
        conn.execute(
            "INSERT INTO core_llm_calls "
            "(session_id, caller_name, content, output, model_label, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sid, caller, "in", output, "gpt-4.1-mini", "2026-06-21T00:00:00Z"),
        )
    conn.commit()
    conn.close()
