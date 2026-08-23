# packages/eval/src/eval/session_scores/tool_success.py
"""Tool success rate evaluators.

Measures weighted error rates for two tool groups:
  - Content retrieval tools (fetch/recall): high-weight, user-facing failures
  - Knowledge write tools (save_note): write-path reliability

Weights reflect user impact: a failed `fetch_subscription_item` (3) is the
worst user-felt failure (no content reaches the agent). `WRITE_WEIGHTS`
collapses to a single entry today; add new write tools at the same weight
or higher.
"""

from knowledge.session_store import ToolCallRow

RETRIEVAL_WEIGHTS: dict[str, int] = {
    "fetch_subscription_item": 3,
    "fetch_user_content": 3,
    "fetch_subscription": 2,
    "ask_about_content": 2,
    "recall": 2,
}
WRITE_WEIGHTS: dict[str, int] = {
    "save_note": 3,
}


def check_content_retrieval_success(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Score weighted success rate of content retrieval tool calls.

    Args:
        tool_calls: All tool calls in the session.

    Returns:
        (score, violations) where score is 1 - (weighted_errors / weighted_total).
        Returns 1.0 with no violations when no retrieval tools were called.
    """
    weighted_total = weighted_errors = 0
    violations: list[str] = []
    for tc in tool_calls:
        w = RETRIEVAL_WEIGHTS.get(tc.tool_name)
        if w is None:
            continue
        weighted_total += w
        if tc.is_error:
            weighted_errors += w
            violations.append(f"{tc.tool_name} failed: {(tc.result or '')[:100]}")
    score = 1.0 - (weighted_errors / weighted_total) if weighted_total else 1.0
    return score, violations


def check_knowledge_save_success(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Score weighted success rate of knowledge write tool calls.

    Args:
        tool_calls: All tool calls in the session.

    Returns:
        (score, violations) where score is 1 - (weighted_errors / weighted_total).
        Returns 1.0 with no violations when no write tools were called.
    """
    weighted_total = weighted_errors = 0
    violations: list[str] = []
    for tc in tool_calls:
        w = WRITE_WEIGHTS.get(tc.tool_name)
        if w is None:
            continue
        weighted_total += w
        if tc.is_error:
            weighted_errors += w
            violations.append(f"{tc.tool_name} failed: {(tc.result or '')[:100]}")
    score = 1.0 - (weighted_errors / weighted_total) if weighted_total else 1.0
    return score, violations
