"""Unit tests for `eval.merge_gates.run_effects.loader`."""

from pathlib import Path

import pytest

from eval.merge_gates.run_effects.loader import (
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


def test_cases_expand_one_fixture_per_case(tmp_path: Path):
    (tmp_path / "c.yaml").write_text(
        "- name: base\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'first'\n"
        "  cases:\n"
        "    - name: second\n"
        "      turns:\n"
        "        - role: user\n"
        "          content: 'other'\n"
    )
    assert fixture_ids(load_fixtures(tmp_path)) == ["base", "base::second"]


def test_a_case_can_override_the_mock_rather_than_the_user_turn(tmp_path: Path):
    """The capability `turn_decisions`' `variations` cannot express.

    There, a variation substitutes only the last user turn. Here the thing that
    varies between cases is usually what the tool hands back — an empty result, a
    wrong item — so a case must be able to replace `mock_tools` while leaving the
    request identical.
    """
    (tmp_path / "c.yaml").write_text(
        "- name: base\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'fetch it'\n"
        "  mock_tools:\n"
        "    fetch_subscription:\n"
        "      - match: {}\n"
        "        result: 'one item'\n"
        "  cases:\n"
        "    - name: empty_first\n"
        "      mock_tools:\n"
        "        fetch_subscription:\n"
        "          - match: {}\n"
        "            result: 'no items'\n"
    )
    base, case = load_fixtures(tmp_path)
    assert base["turns"] == case["turns"]
    assert base["mock_tools"]["fetch_subscription"][0]["result"] == "one item"
    assert case["mock_tools"]["fetch_subscription"][0]["result"] == "no items"


def test_a_case_without_a_name_is_rejected(tmp_path: Path):
    (tmp_path / "c.yaml").write_text(
        "- name: base\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hi'\n"
        "  cases:\n"
        "    - turns:\n"
        "        - role: user\n"
        "          content: 'other'\n"
    )
    with pytest.raises(ValueError, match="case with no `name:`"):
        load_fixtures(tmp_path)


def test_a_fixture_may_name_the_policy_ids_it_guards(tmp_path: Path):
    """Same key `turn_decisions` probes carry, so one ledger spans both surfaces.

    Without it, a rule guarded only by a step-sequence fixture is invisible to
    the ledger — and a rule with zero probes reads identically whether it never
    had one or just lost its last.
    """
    (tmp_path / "c.yaml").write_text(
        "- name: base\n"
        "  policy_ids:\n"
        "    - action.lookup_without_asking\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hi'\n"
    )
    (fixture,) = load_fixtures(tmp_path)
    assert fixture["policy_ids"] == ["action.lookup_without_asking"]


def test_a_case_declaring_an_unknown_key_is_rejected(tmp_path: Path):
    """Cases are validated too, not just the base they override.

    Found by hitting it: a `mock_tools` block indented one level short inside a
    case became a top-level `ask_about_content` key instead. `load_fixtures`
    validated the base fixture and never looked at the expansion, so the fixture
    loaded clean and the mock silently did not exist — the exact silent-green
    the key check was built to stop, entering through the door it did not watch.
    """
    (tmp_path / "c.yaml").write_text(
        "- name: base\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hi'\n"
        "  cases:\n"
        "    - name: typo\n"
        "      ask_about_content:\n"
        "        - match: {}\n"
    )
    with pytest.raises(ValueError, match="ask_about_content"):
        load_fixtures(tmp_path)
