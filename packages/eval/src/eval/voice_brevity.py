# packages/eval/src/eval/voice_brevity.py
"""Voice brevity evaluators.

Measures whether assistant responses are appropriately concise for voice output.
Two distinct limits apply:
  - Summary turns  (immediately following a fetch tool call): 2000 chars
  - Chat turns     (everything else): 800 chars

Scores use median(min(1.0, limit/actual_chars)) so a single long response
does not tank the whole session, but persistent over-length is penalised.
"""

from statistics import median

from knowledge.session_store import TurnRow

_FETCH_TOOLS = frozenset(
    {"fetch_subscription", "fetch_subscription_item", "fetch_user_content"}
)
_SUMMARY_LIMIT = 2000
_CHAT_LIMIT = 800


def _is_summary_turn(turn: TurnRow, turns: list[TurnRow]) -> bool:
    """Check if an assistant turn directly follows a fetch tool call.

    Args:
        turn: The assistant turn to classify.
        turns: All turns in the session.

    Returns:
        True if the most recent non-user preceding event was a fetch tool call.
    """
    preceding = [t for t in turns if t.timestamp < turn.timestamp]
    for prev in sorted(preceding, key=lambda t: t.timestamp, reverse=True):
        if prev.role == "tool_call":
            return any(ft in prev.content for ft in _FETCH_TOOLS)
        if prev.role == "user":
            return False
    return False


def check_voice_brevity_summary(turns: list[TurnRow]) -> tuple[float, list[str]]:
    """Score summary-turn brevity: median(min(1.0, 2000/actual_chars)).

    Args:
        turns: All session turns.

    Returns:
        (score, violations) where score is 1.0 when all summaries are within
        the 2000-char limit and violations lists each over-length summary.
    """
    assistant_turns = [t for t in turns if t.role == "assistant"]
    summary_turns = [t for t in assistant_turns if _is_summary_turn(t, turns)]
    if not summary_turns:
        return 1.0, []
    ratios = [min(1.0, _SUMMARY_LIMIT / max(len(t.content), 1)) for t in summary_turns]
    score = median(ratios)
    violations = [
        f"Summary at {t.timestamp}: {len(t.content)} chars (limit {_SUMMARY_LIMIT})"
        for t in summary_turns
        if len(t.content) > _SUMMARY_LIMIT
    ]
    return score, violations


def check_chat_response_fitness(turns: list[TurnRow]) -> tuple[float, list[str]]:
    """Score chat-turn brevity: median(min(1.0, 800/actual_chars)).

    Args:
        turns: All session turns.

    Returns:
        (score, violations) where score is 1.0 when all chat responses are
        within the 800-char limit and violations lists each over-length turn.
    """
    assistant_turns = [t for t in turns if t.role == "assistant"]
    chat_turns = [t for t in assistant_turns if not _is_summary_turn(t, turns)]
    if not chat_turns:
        return 1.0, []
    ratios = [min(1.0, _CHAT_LIMIT / max(len(t.content), 1)) for t in chat_turns]
    score = median(ratios)
    violations = [
        f"Chat at {t.timestamp}: {len(t.content)} chars (limit {_CHAT_LIMIT})"
        for t in chat_turns
        if len(t.content) > _CHAT_LIMIT
    ]
    return score, violations
