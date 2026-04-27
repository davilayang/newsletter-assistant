# packages/eval/src/eval/truncation.py
"""Tool result truncation rate evaluator.

Measures how often successful tool call results appear to be truncated, i.e.
their character length meets or exceeds the truncation threshold.  A high rate
suggests the agent is working with clipped context and may miss information.
"""

from knowledge.session_store import ToolCallRow

# Results at or beyond this character count are considered potentially truncated.
_TRUNCATION_THRESHOLD: int = 490

# Maximum number of individual violation strings to include in the report.
_MAX_REPORTED: int = 3


def check_tool_result_truncation_rate(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Check the proportion of successful tool results that appear truncated.

    Only successful (non-error) tool calls with a result string are examined.
    The score is ``1.0 - truncation_rate`` so that a session with no truncated
    results scores 1.0.

    Args:
        tool_calls: All tool call rows for a session.

    Returns:
        (score, violations) — 1.0 if no truncation detected.
    """
    results = [tc for tc in tool_calls if tc.result and not tc.is_error]
    if not results:
        return 1.0, []

    truncated = [tc for tc in results if len(tc.result) >= _TRUNCATION_THRESHOLD]  # type: ignore[arg-type]
    violations = [
        f"{tc.tool_name}: result truncated at {len(tc.result)} chars"  # type: ignore[arg-type]
        for tc in truncated[:_MAX_REPORTED]
    ]
    rate = len(truncated) / len(results)
    return max(0.0, 1.0 - rate), violations
