# services/agent/src/agent/evaluators/tools.py
"""Tool call evaluators.

Checks for duplicate tool calls (retry loops) in a session.
"""

from knowledge.session_store import ToolCallRow


def check_duplicate_tool_calls(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Check for consecutive tool calls with identical name and arguments.

    Catches retry loops where the LLM calls the same tool with the same
    arguments twice in a row. Intentional re-calls with different arguments
    (e.g., fetch with bypass_truncation=true after false) are not flagged.

    Returns:
        (score, violations) — score is 1.0 if no duplicates, 0.0 if any found.
    """
    if len(tool_calls) < 2:
        return 1.0, []

    violations = []
    sorted_calls = sorted(tool_calls, key=lambda tc: tc.timestamp)

    for i in range(1, len(sorted_calls)):
        prev = sorted_calls[i - 1]
        curr = sorted_calls[i]

        if curr.tool_name == prev.tool_name and curr.arguments == prev.arguments:
            violations.append(
                f"Duplicate {curr.tool_name}({curr.arguments[:60]}) "
                f"at {curr.timestamp} (same as {prev.timestamp})"
            )

    score = 1.0 if not violations else 0.0
    return score, violations
