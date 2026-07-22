"""Unit tests for the deterministic replay runner.

PR C runner is replay-style: the YAML authors every turn (user / assistant
with `tool_calls` / tool). The runner dispatches tool calls through the
mock-tool dispatcher, records `CapturedToolCall` for each, and persists
session_store rows. PR D layers a real LLM-driven mode on top.
"""

import json

from pathlib import Path

import pytest

from eval.merge_gates.agent_session.runner import RunResult, run_fixture
from knowledge import session_store


@pytest.fixture
def healthy_fixture() -> dict:
    return {
        "name": "healthy_inline",
        "turns": [
            {"role": "user", "content": "fetch the latest kp queue item"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "name": "fetch_subscription_item",
                        "arguments": json.dumps(
                            {"source": "kp_queue", "content_id": "kp_queue::abc"}
                        ),
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_name": "fetch_subscription_item",
            },
            {
                "role": "assistant",
                "content": "Got it — the latest piece talks about X and Y.",
            },
        ],
        "mock_tools": {
            "fetch_subscription_item": [
                {
                    "match": {"source": "kp_queue"},
                    "result": "# Latest KP item\nReal content text.",
                }
            ]
        },
    }


@pytest.mark.asyncio
async def test_run_fixture_captures_tool_call_with_mock_result(
    tmp_path: Path, healthy_fixture: dict
):
    result = await run_fixture(healthy_fixture, tmp_dir=tmp_path)
    assert isinstance(result, RunResult)
    assert len(result.captured) == 1
    captured = result.captured[0]
    assert captured.name == "fetch_subscription_item"
    assert captured.result.startswith("# Latest KP item")
    assert captured.arguments == {
        "source": "kp_queue",
        "content_id": "kp_queue::abc",
    }


@pytest.mark.asyncio
async def test_run_fixture_persists_session_rows(tmp_path: Path, healthy_fixture: dict):
    result = await run_fixture(healthy_fixture, tmp_dir=tmp_path)
    row = session_store.get_session(result.session_id, db_path=result.paths.sessions_db)
    assert row is not None
    assert row.ended_at is not None

    turns = session_store.get_session_turns(
        result.session_id, db_path=result.paths.sessions_db
    )
    assert len(turns) >= 2
    user_turns = [t for t in turns if t.role == "user"]
    assert user_turns[0].content == "fetch the latest kp queue item"

    tool_calls = session_store.get_tool_calls(
        result.session_id, db_path=result.paths.sessions_db
    )
    assert len(tool_calls) == 1
    assert tool_calls[0].tool_name == "fetch_subscription_item"


@pytest.mark.asyncio
async def test_run_fixture_persisted_args_match_captured_args_on_malformed_json(
    tmp_path: Path, healthy_fixture: dict
):
    healthy_fixture["turns"][1]["tool_calls"][0]["arguments"] = "not valid json {"
    result = await run_fixture(healthy_fixture, tmp_dir=tmp_path)
    persisted = session_store.get_tool_calls(
        result.session_id, db_path=result.paths.sessions_db
    )[0].arguments
    assert json.loads(persisted) == result.captured[0].arguments


@pytest.mark.asyncio
async def test_run_fixture_with_empty_mock_result_still_completes(
    tmp_path: Path, healthy_fixture: dict
):
    healthy_fixture["mock_tools"]["fetch_subscription_item"][0]["result"] = ""
    result = await run_fixture(healthy_fixture, tmp_dir=tmp_path)
    assert result.captured[0].result == ""


@pytest.mark.asyncio
async def test_run_fixture_from_session_returns_recorded_output(tmp_path: Path):
    source_db = tmp_path / "source_sessions.db"
    _seed_source_core_llm_call(
        source_db, "newsletter-abc", "ask_about_content", "recorded answer"
    )

    fixture = {
        "name": "from_session_demo",
        "turns": [
            {"role": "user", "content": "what does it say?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "name": "ask_about_content",
                        "arguments": '{"content_id": "x"}',
                    }
                ],
            },
            {"role": "tool", "tool_call_name": "ask_about_content"},
        ],
        "mock_tools": {
            "ask_about_content": [
                {
                    "match": {"content_id": "x"},
                    "from_session": "newsletter-abc",
                    "turn_ordinal": 1,
                }
            ]
        },
    }

    tmp_iso = tmp_path / "iso"
    tmp_iso.mkdir()
    result = await run_fixture(fixture, tmp_dir=tmp_iso, source_sessions_db=source_db)
    assert result.captured[0].result == "recorded answer"


def _seed_source_core_llm_call(
    db_path: Path, session_id: str, caller: str, output: str
) -> None:
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE sessions "
        "(session_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE core_llm_calls ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "session_id TEXT NOT NULL, caller_name TEXT NOT NULL, "
        "instruction TEXT, content TEXT NOT NULL, output TEXT NOT NULL, "
        "schema_name TEXT, prompt_label TEXT, "
        "model_label TEXT NOT NULL, is_fallback INTEGER NOT NULL DEFAULT 0, "
        "duration_ms REAL, input_tokens INTEGER, output_tokens INTEGER, "
        "cached_tokens INTEGER, generation_hash TEXT, timestamp TEXT NOT NULL"
        ")"
    )
    conn.execute(
        "INSERT INTO sessions (session_id, started_at) VALUES (?, ?)",
        (session_id, "2026-06-21T00:00:00Z"),
    )
    conn.execute(
        "INSERT INTO core_llm_calls "
        "(session_id, caller_name, content, output, model_label, timestamp) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (session_id, caller, "in", output, "gpt-4.1-mini", "2026-06-21T00:00:00Z"),
    )
    conn.commit()
    conn.close()


@pytest.mark.asyncio
async def test_run_fixture_simulate_crash_leaves_ended_at_null(
    tmp_path: Path, healthy_fixture: dict
):
    healthy_fixture["simulate_crash"] = True
    result = await run_fixture(healthy_fixture, tmp_dir=tmp_path)
    row = session_store.get_session(result.session_id, db_path=result.paths.sessions_db)
    assert row is not None
    assert row.ended_at is None
