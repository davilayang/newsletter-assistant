"""Latency assertion over recorded llm_events.

- `check_ttft_p90_under_ms` — 90th-percentile time-to-first-token across
  every recorded LLM event in the session, under the threshold the
  fixture declares. Catches latency outliers.
"""

import math

from eval.merge_gates.run_effects.assertions._result import AssertionResult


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
            detail=(
                f"p90 ttft {p90:.0f}ms exceeds threshold {threshold_ms:.0f}ms "
                f"(n={len(samples)})"
            ),
        )
    return AssertionResult(
        passed=True,
        name="ttft_p90_under_ms",
        detail=(
            f"p90 ttft {p90:.0f}ms within threshold {threshold_ms:.0f}ms "
            f"(n={len(samples)})"
        ),
    )
