# packages/eval/src/eval/summary_conciseness.py
"""Summary conciseness evaluator.

Checks that article summaries delivered after a successful fetch contain
exactly 2-3 sentences. Voice output longer than 3 sentences is hard to follow;
fewer than 2 is too thin to be useful.

Sentence scoring tiers:
    2-3 sentences → 1.0  (ideal)
    1 or 4        → 0.7  (borderline)
    anything else → 0.3  (too long or too short)
"""

import re

from knowledge.session_store import ToolCallRow, TurnRow

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_FETCH_TOOLS = frozenset(
    {"fetch_subscription_item", "fetch_user_content", "fetch_subscription"}
)


def _summary_turns(
    tool_calls: list[ToolCallRow], turns: list[TurnRow]
) -> list[TurnRow]:
    """Get assistant turns that directly follow a successful fetch tool call.

    Args:
        tool_calls: All tool calls in the session.
        turns: All turns in the session.

    Returns:
        Assistant turns whose most recent preceding tool event was a fetch.
    """
    fetch_times = {
        tc.timestamp
        for tc in tool_calls
        if tc.tool_name in _FETCH_TOOLS and not tc.is_error
    }
    if not fetch_times:
        return []
    result = []
    for turn in turns:
        if turn.role != "assistant":
            continue
        preceding = [t for t in turns if t.timestamp < turn.timestamp]
        for prev in sorted(preceding, key=lambda t: t.timestamp, reverse=True):
            if prev.role == "tool_call" and any(
                ft in prev.content for ft in _FETCH_TOOLS
            ):
                result.append(turn)
                break
            if prev.role == "user":
                break
    return result


def check_summary_conciseness(
    tool_calls: list[ToolCallRow], turns: list[TurnRow]
) -> tuple[float, list[str]]:
    """Score whether post-fetch summaries contain 2-3 sentences.

    Args:
        tool_calls: All tool calls in the session.
        turns: All turns in the session.

    Returns:
        (score, violations) where score is the mean per-turn sentence-count
        score. Returns 1.0 with no violations when no summary turns exist.
    """
    s_turns = _summary_turns(tool_calls, turns)
    if not s_turns:
        return 1.0, []
    scores: list[float] = []
    violations: list[str] = []
    for turn in s_turns:
        sentences = [s for s in _SENT_SPLIT.split(turn.content) if len(s) > 15]
        n = len(sentences)
        score = {2: 1.0, 3: 1.0, 1: 0.7, 4: 0.7}.get(n, 0.3)
        scores.append(score)
        if n > 3 or n < 2:
            violations.append(f"{n} sentences at {turn.timestamp} (target 2-3)")
    return (sum(scores) / len(scores) if scores else 1.0), violations
