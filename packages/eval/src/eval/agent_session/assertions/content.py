"""Content assertions over captured tool calls.

Currently one check: `tool_result_non_empty` — every captured tool result
is non-empty. Catches failure mode #1 (silent tool errors) and edge mock
failures where the canned literal is empty.
"""

from dataclasses import dataclass
from typing import Any

from eval.agent_session.assertions._result import AssertionResult


@dataclass
class CapturedToolCall:
    name: str
    arguments: dict[str, Any]
    result: str


def check_tool_result_non_empty(
    captured: list[CapturedToolCall],
) -> AssertionResult:
    empty = [c.name for c in captured if not (c.result or "").strip()]
    if empty:
        return AssertionResult(
            passed=False,
            name="tool_result_non_empty",
            detail=f"empty tool results from: {empty}",
        )
    return AssertionResult(
        passed=True,
        name="tool_result_non_empty",
        detail=f"{len(captured)} tool result(s) non-empty",
    )
