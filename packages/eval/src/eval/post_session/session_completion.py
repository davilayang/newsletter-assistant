# packages/eval/src/eval/session_completion.py
"""Session completion evaluator.

Binary: was the session "productive"?
At least one successful content fetch or note save AND 3+ user turns.
"""

from knowledge.session_store import ToolCallRow, TurnRow

_CONTENT_TOOLS = frozenset(
    {"fetch_subscription_item", "fetch_user_content", "fetch_subscription"}
)


def check_session_completion(
    tool_calls: list[ToolCallRow], turns: list[TurnRow]
) -> tuple[float, list[str]]:
    has_fetch = any(
        tc.tool_name in _CONTENT_TOOLS and not tc.is_error for tc in tool_calls
    )
    has_save = any(tc.tool_name == "save_note" and not tc.is_error for tc in tool_calls)
    user_turns = [t for t in turns if t.role == "user"]
    productive = (has_fetch or has_save) and len(user_turns) >= 3
    return (1.0 if productive else 0.0), (
        [] if productive else ["Session not productive"]
    )
