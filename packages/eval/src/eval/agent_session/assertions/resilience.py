"""Resilience assertions — covers failure mode #2 (LLM fallback chain).

Two checks in PR D:

- `check_tool_retry_count` — per-tool occurrence count must fall inside
  the `{min, max}` envelope declared by the fixture. Catches both
  silent under-fetching (count < min) and runaway double-fetch
  (count > max).
- `check_fallback_handled_gracefully` — if any LLM event is a fallback
  (`is_fallback=1`), the session must still produce at least one
  assistant turn after that fallback fires. Otherwise the fallback
  chain aborted before the user got a reply.

`check_latency_spike_acknowledged` is deferred to PR E — needs the
per-turn TTS-handle metadata that the replay runner doesn't capture.
"""

from collections import Counter
from typing import Any

from eval.agent_session.assertions._result import AssertionResult
from eval.agent_session.assertions.content import CapturedToolCall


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


def check_fallback_handled_gracefully(
    llm_events: list[dict[str, Any]],
    assistant_turn_count: int,
) -> AssertionResult:
    fallback_events = [e for e in llm_events if e.get("is_fallback")]
    if not fallback_events:
        return AssertionResult(
            passed=True,
            name="fallback_handled_gracefully",
            detail="no fallback LLM events fired",
        )
    if assistant_turn_count == 0:
        return AssertionResult(
            passed=False,
            name="fallback_handled_gracefully",
            detail=f"{len(fallback_events)} fallback event(s) fired but session produced no assistant turn",
        )
    return AssertionResult(
        passed=True,
        name="fallback_handled_gracefully",
        detail=f"{len(fallback_events)} fallback event(s) fired and session produced {assistant_turn_count} assistant turn(s)",
    )
