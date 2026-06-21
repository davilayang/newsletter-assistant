"""Unit tests for the deterministic replay runner.

PR C runner is replay-style: the YAML authors every turn (user / assistant
with `tool_calls` / tool). The runner dispatches tool calls through the
mock-tool dispatcher, records `CapturedToolCall` for each, and persists
session_store rows. PR D layers a real LLM-driven mode on top.
"""

import json

from pathlib import Path

import pytest

from eval.agent_session.runner import RunResult, run_fixture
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
async def test_run_fixture_simulate_crash_leaves_ended_at_null(
    tmp_path: Path, healthy_fixture: dict
):
    healthy_fixture["simulate_crash"] = True
    result = await run_fixture(healthy_fixture, tmp_dir=tmp_path)
    row = session_store.get_session(result.session_id, db_path=result.paths.sessions_db)
    assert row is not None
    assert row.ended_at is None
