"""Tests for the assertion engine that wires fixture YAML → checks."""

import json

from pathlib import Path

import pytest

from eval.merge_gates.agent_session.runner import collect_assertions, run_fixture


def _base_fixture() -> dict:
    return {
        "name": "glue",
        "turns": [
            {"role": "user", "content": "fetch"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "name": "fetch_subscription_item",
                        "arguments": json.dumps(
                            {"source": "kp_queue", "bypass_truncation": True}
                        ),
                    }
                ],
            },
            {"role": "tool", "tool_call_name": "fetch_subscription_item"},
        ],
        "mock_tools": {
            "fetch_subscription_item": [
                {"match": {"source": "kp_queue"}, "result": "non-empty"}
            ]
        },
        "session_assert": {"ended_at_populated": True},
        "tool_argument_shape": {
            "fetch_subscription_item": {"forbid_string_booleans": ["bypass_truncation"]}
        },
    }


@pytest.mark.asyncio
async def test_collect_assertions_all_pass(tmp_path: Path):
    fixture = _base_fixture()
    result = await run_fixture(fixture, tmp_dir=tmp_path)
    assertions = collect_assertions(fixture, result)
    assert all(a.passed for a in assertions), [
        (a.name, a.detail) for a in assertions if not a.passed
    ]
    names = {a.name for a in assertions}
    assert "tool_result_non_empty" in names
    assert "ended_at_populated" in names
    assert "forbid_string_booleans" in names


@pytest.mark.asyncio
async def test_collect_assertions_flags_empty_tool_result(tmp_path: Path):
    fixture = _base_fixture()
    fixture["mock_tools"]["fetch_subscription_item"][0]["result"] = ""
    result = await run_fixture(fixture, tmp_dir=tmp_path)
    assertions = collect_assertions(fixture, result)
    failed = [a for a in assertions if not a.passed]
    assert any(a.name == "tool_result_non_empty" for a in failed)


@pytest.mark.asyncio
async def test_collect_assertions_flags_string_boolean_violation(tmp_path: Path):
    fixture = _base_fixture()
    fixture["turns"][1]["tool_calls"][0]["arguments"] = json.dumps(
        {"source": "kp_queue", "bypass_truncation": "true"}
    )
    result = await run_fixture(fixture, tmp_dir=tmp_path)
    assertions = collect_assertions(fixture, result)
    failed = [a for a in assertions if not a.passed]
    assert any(a.name == "forbid_string_booleans" for a in failed)
