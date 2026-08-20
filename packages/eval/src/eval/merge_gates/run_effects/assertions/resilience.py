"""Resilience assertion over the captured tool calls.

- `check_tool_retry_count` — per-tool occurrence count must fall inside
  the `{min, max}` envelope declared by the fixture. Catches both
  silent under-fetching (count < min) and runaway double-fetch
  (count > max).

The LLM fallback chain has no assertion here: this gate never exercises
it, because replay mode authors the assistant turns outright and LLM
mode calls the eval client directly, so production's FallbackAdapter is
in neither path.
"""

from collections import Counter

from eval.merge_gates.run_effects.assertions._result import AssertionResult
from eval.merge_gates.run_effects.assertions.content import CapturedToolCall


def check_tool_retry_count(
    captured: list[CapturedToolCall],
    spec: dict[str, dict[str, int]],
) -> AssertionResult:
    if not spec:
        return AssertionResult(
            passed=True, name="tool_retry_count", detail="no retry-count spec declared"
        )
    counts = Counter(c.name for c in captured)
    violations: list[str] = []
    for tool_name, bounds in spec.items():
        observed = counts.get(tool_name, 0)
        lo = float(bounds.get("min", 0))
        hi = float(bounds.get("max", float("inf")))
        if observed < lo or observed > hi:
            violations.append(f"{tool_name}: observed={observed} not in [{lo}, {hi}]")
    if violations:
        return AssertionResult(
            passed=False,
            name="tool_retry_count",
            detail=f"tool-retry envelope breached: {violations}",
        )
    return AssertionResult(
        passed=True,
        name="tool_retry_count",
        detail=f"all tool-retry envelopes within bounds: {dict(counts)}",
    )
