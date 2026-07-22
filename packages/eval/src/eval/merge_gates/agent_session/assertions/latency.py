"""Latency assertions over recorded llm_events + session duration.

Two checks here:

- `check_ttft_p90_under_ms` — 90th-percentile TTFT across every
  recorded LLM event in the session under the configured threshold.
- `check_total_duration_under_ms` — wall-clock session duration under
  the configured threshold.

Failure mode #11 in the survey (latency outliers).
"""

import math

from eval.merge_gates.agent_session.assertions._result import AssertionResult


def _p90(values: list[float]) -> float:
    sorted_vals = sorted(values)
    rank = (len(sorted_vals) - 1) * 0.9
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return sorted_vals[lo]
    frac = rank - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def check_ttft_p90_under_ms(
    ttft_values_ms: list[float | None], threshold_ms: float
) -> AssertionResult:
    samples = [v for v in ttft_values_ms if v is not None]
    if not samples:
        return AssertionResult(
            passed=True,
            name="ttft_p90_under_ms",
            detail="no ttft samples recorded; assertion noop",
        )
    p90 = _p90(samples)
    if p90 > threshold_ms:
        return AssertionResult(
            passed=False,
            name="ttft_p90_under_ms",
            detail=f"p90 ttft {p90:.0f}ms exceeds threshold {threshold_ms:.0f}ms (n={len(samples)})",
        )
    return AssertionResult(
        passed=True,
        name="ttft_p90_under_ms",
        detail=f"p90 ttft {p90:.0f}ms within threshold {threshold_ms:.0f}ms (n={len(samples)})",
    )


def check_total_duration_under_ms(
    duration_ms: float | None, threshold_ms: float
) -> AssertionResult:
    if duration_ms is None:
        return AssertionResult(
            passed=True,
            name="total_duration_under_ms",
            detail="session duration not measured; assertion noop",
        )
    if duration_ms > threshold_ms:
        return AssertionResult(
            passed=False,
            name="total_duration_under_ms",
            detail=f"session duration {duration_ms:.0f}ms exceeds threshold {threshold_ms:.0f}ms",
        )
    return AssertionResult(
        passed=True,
        name="total_duration_under_ms",
        detail=f"session duration {duration_ms:.0f}ms within threshold {threshold_ms:.0f}ms",
    )
