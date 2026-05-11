# packages/eval/src/eval/workflow.py
"""Workflow adherence evaluator.

Checks that tool calls respect prerequisite ordering — e.g. ``fetch_subscription``
must be called before ``fetch_subscription_item``, and either
``fetch_subscription_item`` or ``fetch_user_content`` before ``ask_about_content``.
"""

from knowledge.session_store import ToolCallRow

# Maps a tool name to the set of tools that must have succeeded before it runs.
PREREQUISITES: dict[str, set[str]] = {
    "fetch_subscription_item": {"fetch_subscription"},
    "ask_about_content": {"fetch_subscription_item", "fetch_user_content"},
}


def check_workflow_adherence(
    tool_calls: list[ToolCallRow],
) -> tuple[float, list[str]]:
    """Check that tool calls follow required prerequisite ordering.

    A violation is recorded when a tool that has prerequisites is called
    without any of those prerequisites having succeeded first.  Only
    non-error completions mark a tool as "seen".

    Args:
        tool_calls: All tool call rows for a session, in call order.

    Returns:
        (score, violations) — 1.0 if all prerequisites satisfied.
    """
    seen: set[str] = set()
    violations: list[str] = []

    for tc in tool_calls:
        prereqs = PREREQUISITES.get(tc.tool_name)
        if prereqs and not prereqs.intersection(seen):
            violations.append(f"{tc.tool_name} called without prerequisite {prereqs}")
        if not tc.is_error:
            seen.add(tc.tool_name)

    total = sum(1 for tc in tool_calls if tc.tool_name in PREREQUISITES)
    if not total:
        return 1.0, []
    return max(0.0, 1.0 - len(violations) / total), violations
