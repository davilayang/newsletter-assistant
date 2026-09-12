"""Tests for the assertion engine that wires fixture YAML → checks."""

import json

from pathlib import Path

import pytest

from eval.merge_gates.run_effects.runner import collect_assertions, run_fixture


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
        "resilience": {
            "tool_retry_count": {"fetch_subscription_item": {"min": 1, "max": 1}}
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
    assert "tool_retry_count" in names


@pytest.mark.asyncio
async def test_collect_assertions_flags_empty_tool_result(tmp_path: Path):
    fixture = _base_fixture()
    fixture["mock_tools"]["fetch_subscription_item"][0]["result"] = ""
    result = await run_fixture(fixture, tmp_dir=tmp_path)
    assertions = collect_assertions(fixture, result)
    failed = [a for a in assertions if not a.passed]
    assert any(a.name == "tool_result_non_empty" for a in failed)


@pytest.mark.asyncio
async def test_collect_assertions_flags_retry_count_breach(tmp_path: Path):
    """Replaced `..._flags_string_boolean_violation` on 2026-09-12.

    That test drove `forbid_string_booleans`, deleted along with
    `tool_argument_shape` when its only fixture turned out to script a parameter
    production removed on 2026-04-18. This exercises the same glue path — a
    fixture-declared block reaching its checker and coming back red — through the
    assertion that survived.
    """
    fixture = _base_fixture()
    fixture["resilience"]["tool_retry_count"]["fetch_subscription_item"] = {
        "min": 2,
        "max": 2,
    }
    result = await run_fixture(fixture, tmp_dir=tmp_path)
    assertions = collect_assertions(fixture, result)
    failed = [a for a in assertions if not a.passed]
    assert any(a.name == "tool_retry_count" for a in failed)
