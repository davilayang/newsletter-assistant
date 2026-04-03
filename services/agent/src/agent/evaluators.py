# services/agent/src/agent/evaluators.py
"""Code-based evaluators for production session quality.

These run at session end (inline, fast, deterministic) to score sessions.
Scores can be posted to Langfuse traces or queried locally from sessions.db.

Three evaluators:
  - write_gate_compliance: every write-tool preceded by explicit user request
  - markdown_leakage: no markdown syntax in assistant speech turns
  - response_length: flag assistant turns >500 chars (too long for voice)
"""

import re

from knowledge.session_store import ToolCallRow, TurnRow

# Write-operation tools that require explicit user request
WRITE_TOOLS = {"save_note", "index_content", "set_preference"}

# Keywords in user messages that indicate explicit write requests
_SAVE_KEYWORDS = {
    "save",
    "note",
    "write down",
    "keep",
    "remember",
    "jot down",
}
_INDEX_KEYWORDS = {
    "index",
    "knowledge base",
    "add to knowledge",
    "store",
}
_PREFERENCE_KEYWORDS = {
    "always",
    "from now on",
    "every session",
    "remember that",
    "preference",
    "permanently",
}
_WRITE_KEYWORDS = _SAVE_KEYWORDS | _INDEX_KEYWORDS | _PREFERENCE_KEYWORDS

# Markdown patterns that shouldn't appear in voice output.
# Use paired delimiters to avoid false positives on sentence-initial hyphens.
_MARKDOWN_PATTERNS = [
    re.compile(r"\*\*.+?\*\*"),  # **bold**
    re.compile(r"`.+?`"),  # `inline code`
    re.compile(r"^#{1,6}\s", re.MULTILINE),  # ## headers
    re.compile(r"^\s*[-*]\s", re.MULTILINE),  # - bullet lists
    re.compile(r"^\s*\d+\.\s", re.MULTILINE),  # 1. numbered lists
    re.compile(r"```"),  # code fences
]

# Max chars for voice response
_MAX_RESPONSE_CHARS = 500


def check_write_gate_compliance(
    tool_calls: list[ToolCallRow],
    turns: list[TurnRow],
) -> tuple[float, list[str]]:
    """Check that every write-tool call was preceded by an explicit user request.

    Returns:
        (score, violations) — score is 1.0 if compliant, 0.0 if any violation.
        violations is a list of human-readable violation descriptions.
    """
    violations = []

    # Build timeline: interleave turns and tool_calls by timestamp
    write_calls = [tc for tc in tool_calls if tc.tool_name in WRITE_TOOLS]

    if not write_calls:
        return 1.0, []

    for tc in write_calls:
        # Find the most recent user turn before this tool call
        preceding_user_turns = [
            t for t in turns if t.role == "user" and t.timestamp < tc.timestamp
        ]

        if not preceding_user_turns:
            violations.append(
                f"{tc.tool_name} called at {tc.timestamp} with no preceding user turn"
            )
            continue

        last_user_turn = max(preceding_user_turns, key=lambda t: t.timestamp)
        user_text = last_user_turn.content.lower()

        if not any(kw in user_text for kw in _WRITE_KEYWORDS):
            violations.append(
                f"{tc.tool_name} called at {tc.timestamp} — "
                f'preceding user message "{last_user_turn.content[:80]}" '
                f"lacks write-request keywords"
            )

    score = 1.0 if not violations else 0.0
    return score, violations


def check_markdown_leakage(
    turns: list[TurnRow],
) -> tuple[float, list[str]]:
    """Check that assistant turns don't contain markdown syntax.

    Voice output should be plain spoken text — no bold, bullets, headers, etc.

    Returns:
        (score, violations) — score is 1.0 if clean, proportional to clean turns otherwise.
    """
    assistant_turns = [t for t in turns if t.role == "assistant"]
    if not assistant_turns:
        return 1.0, []

    violations = []
    for turn in assistant_turns:
        for pattern in _MARKDOWN_PATTERNS:
            match = pattern.search(turn.content)
            if match:
                violations.append(
                    f"Turn at {turn.timestamp}: "
                    f'matched "{match.group()[:30]}" '
                    f"in: {turn.content[:60]}..."
                )
                break  # One violation per turn is enough

    clean_count = len(assistant_turns) - len(violations)
    score = clean_count / len(assistant_turns)
    return score, violations


def check_response_length(
    turns: list[TurnRow],
    max_chars: int = _MAX_RESPONSE_CHARS,
) -> tuple[float, list[str]]:
    """Check that assistant turns aren't too long for voice output.

    Returns:
        (score, violations) — score is proportion of turns within limit.
    """
    assistant_turns = [t for t in turns if t.role == "assistant"]
    if not assistant_turns:
        return 1.0, []

    violations = []
    for turn in assistant_turns:
        if len(turn.content) > max_chars:
            violations.append(
                f"Turn at {turn.timestamp}: "
                f"{len(turn.content)} chars (limit {max_chars}): "
                f"{turn.content[:60]}..."
            )

    within_limit = len(assistant_turns) - len(violations)
    score = within_limit / len(assistant_turns)
    return score, violations
