# services/agent/src/agent/evaluators/rate_limit.py
"""Write-tool rate limit evaluator.

Checks that the number of write-operation tool calls in a session
does not exceed a configurable limit.  Catches runaway injection
loops or LLM confusion that produces excessive writes.
"""

from knowledge.session_store import ToolCallRow

from eval.post_session.write_gate import WRITE_TOOLS


def check_write_tool_rate(
    tool_calls: list[ToolCallRow],
    max_writes_per_session: int = 10,
) -> tuple[float, list[str]]:
    """Check that write-tool calls do not exceed the session limit.

    Returns:
        (score, warnings) — always 1.0 (warning-only, does not penalize).
        Warnings list excessive writes for operator review.
    """
    write_count = sum(1 for tc in tool_calls if tc.tool_name in WRITE_TOOLS)

    if write_count > max_writes_per_session:
        return 1.0, [
            f"Write tool calls ({write_count}) exceed session limit "
            f"({max_writes_per_session}): "
            + ", ".join(
                f"{tc.tool_name}@{tc.timestamp}"
                for tc in tool_calls
                if tc.tool_name in WRITE_TOOLS
            )
        ]

    return 1.0, []
