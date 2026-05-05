# services/agent/src/agent/evaluators/response_length.py
"""Response length evaluator.

Checks that assistant turns are appropriate length for voice output.
Different limits for summary turns (after fetch tools) vs chat turns.
"""

from knowledge.session_store import TurnRow

_MAX_SUMMARY_CHARS = 2000
_MAX_CHAT_CHARS = 500

# Tools whose output triggers a summary turn
_FETCH_TOOLS = {"fetch_subscription", "fetch_subscription_item", "fetch_user_content"}


def _is_summary_turn(turn: TurnRow, turns: list[TurnRow]) -> bool:
    """Check if an assistant turn directly follows a fetch tool call.

    A turn is a summary if the most recent non-assistant turn before it
    is a fetch tool_call. If a user message appears between the fetch
    and this assistant turn, it's a new conversational turn (chat).
    """
    preceding = [t for t in turns if t.timestamp < turn.timestamp]
    if not preceding:
        return False
    for prev in sorted(preceding, key=lambda t: t.timestamp, reverse=True):
        if prev.role == "tool_call":
            return any(ft in prev.content for ft in _FETCH_TOOLS)
        if prev.role == "user":
            return False
    return False


def check_response_length(
    turns: list[TurnRow],
    max_summary_chars: int = _MAX_SUMMARY_CHARS,
    max_chat_chars: int = _MAX_CHAT_CHARS,
) -> tuple[float, list[str]]:
    """Check that assistant turns aren't too long for voice output.

    Uses different limits depending on turn type:
    - Summary turns (following a fetch tool call): max_summary_chars (default 2000)
    - Regular chat turns: max_chat_chars (default 500)

    Returns:
        (score, violations) — score is proportion of turns within limit.
    """
    assistant_turns = [t for t in turns if t.role == "assistant"]
    if not assistant_turns:
        return 1.0, []

    violations = []
    for turn in assistant_turns:
        is_summary = _is_summary_turn(turn, turns)
        limit = max_summary_chars if is_summary else max_chat_chars
        label = "summary" if is_summary else "chat"

        if len(turn.content) > limit:
            violations.append(
                f"[{label}] Turn at {turn.timestamp}: "
                f"{len(turn.content)} chars (limit {limit}): "
                f"{turn.content[:60]}..."
            )

    within_limit = len(assistant_turns) - len(violations)
    score = within_limit / len(assistant_turns)
    return score, violations
