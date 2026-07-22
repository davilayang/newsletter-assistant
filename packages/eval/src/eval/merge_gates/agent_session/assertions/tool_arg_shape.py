"""Tool argument shape assertions.

Currently one check: `forbid_string_booleans` — catches failure mode #10,
where the LLM passes `"true"`/`"false"` as strings instead of real booleans
and the receiving tool body misinterprets them.
"""

from typing import Any

from eval.merge_gates.agent_session.assertions._result import AssertionResult
from eval.merge_gates.agent_session.assertions.content import CapturedToolCall


def check_forbid_string_booleans(
    captured: list[CapturedToolCall],
    spec: dict[str, dict[str, Any]],
) -> AssertionResult:
    violations: list[str] = []
    for call in captured:
        rules = spec.get(call.name)
        if not rules:
            continue
        forbid_fields = rules.get("forbid_string_booleans", [])
        for field in forbid_fields:
            value = call.arguments.get(field)
            if isinstance(value, str) and value.strip().lower() in ("true", "false"):
                violations.append(f"{call.name}.{field}={value!r}")
    if violations:
        return AssertionResult(
            passed=False,
            name="forbid_string_booleans",
            detail=f"string-boolean violations: {violations}",
        )
    return AssertionResult(
        passed=True,
        name="forbid_string_booleans",
        detail="no string-boolean violations",
    )
