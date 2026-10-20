"""Content assertions over captured tool calls.

Currently one check: `tool_result_non_empty` — every captured tool result
is non-empty. Catches failure mode #1 (silent tool errors) and edge mock
failures where the canned literal is empty.
"""

from dataclasses import dataclass
from typing import Any

from eval._shared.common import fold_for_match
from eval.merge_gates.run_effects.assertions._result import AssertionResult


@dataclass
class CapturedToolCall:
    name: str
    arguments: dict[str, Any]
    result: str
    # True when the fixture had no mock rule for this call, so `result` is a
    # harness placeholder rather than anything the fixture authored.
    mock_miss: bool = False


def check_response_must_not_contain(
    assistant_contents: list[str], forbidden_phrases: list[str]
) -> AssertionResult:
    if not forbidden_phrases:
        return AssertionResult(
            passed=True,
            name="response_must_not_contain",
            detail="no forbidden phrases declared; assertion noop",
        )
    hits: list[tuple[str, str]] = []
    for content in assistant_contents:
        lowered = fold_for_match(content)
        for phrase in forbidden_phrases:
            if fold_for_match(phrase) in lowered:
                hits.append((phrase, content[:80]))
    if hits:
        return AssertionResult(
            passed=False,
            name="response_must_not_contain",
            detail=f"forbidden phrases found: {hits}",
        )
    return AssertionResult(
        passed=True,
        name="response_must_not_contain",
        detail=(
            f"no forbidden phrases across {len(assistant_contents)} assistant turn(s)"
        ),
    )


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
