# services/agent/src/agent/evaluators/latency.py
"""TTFT latency evaluator.

Checks that LLM time-to-first-token stays within acceptable limits
for a voice assistant (user is waiting in silence).
"""

from knowledge.session_store import LLMEventRow

_MAX_TTFT_MS = 2000  # 2 seconds — beyond this feels broken in voice


def check_ttft_latency(
    llm_events: list[LLMEventRow],
    max_ttft_ms: float = _MAX_TTFT_MS,
) -> tuple[float, list[str]]:
    """Check that LLM time-to-first-token is within acceptable limits.

    Args:
        llm_events: LLM events from a session.
        max_ttft_ms: Maximum acceptable TTFT in milliseconds (default 2000).

    Returns:
        (score, violations) — score is proportion of calls within limit.
        violations list each slow call with model label and TTFT.
    """
    events_with_ttft = [e for e in llm_events if e.ttft_ms is not None]
    if not events_with_ttft:
        return 1.0, []

    violations = []
    for event in events_with_ttft:
        if event.ttft_ms > max_ttft_ms:
            violations.append(
                f"[{event.model_label}] {event.ttft_ms:.0f}ms TTFT "
                f"(limit {max_ttft_ms:.0f}ms) at {event.timestamp}"
                + (" [fallback]" if event.is_fallback else "")
            )

    within_limit = len(events_with_ttft) - len(violations)
    score = within_limit / len(events_with_ttft)
    return score, violations
