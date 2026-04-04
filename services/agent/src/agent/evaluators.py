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

from dataclasses import dataclass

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

# Markdown patterns split by speech impact.
# High-impact: TTS reads symbols aloud or produces broken output.
# Low-impact: sounds acceptable or handled by speech replacement rules.
_HIGH_IMPACT_PATTERNS = [
    (re.compile(r"^#{1,6}\s", re.MULTILINE), "header"),
    (re.compile(r"```"), "code fence"),
    (re.compile(r"\[.+?\]\(.+?\)"), "link"),
    (re.compile(r"\|.+?\|"), "table"),
    (re.compile(r"^---+$", re.MULTILINE), "horizontal rule"),
]
_LOW_IMPACT_PATTERNS = [
    (re.compile(r"\*\*.+?\*\*"), "bold"),
    (re.compile(r"`.+?`"), "inline code"),
    (re.compile(r"^\s*[-*]\s", re.MULTILINE), "bullet list"),
    # Numbered lists (1. 2. 3.) sound natural in speech — not flagged
]

# Max chars for voice responses — different limits by turn type.
# Summary turns follow fetch tool calls and are expected to be longer.
_MAX_SUMMARY_CHARS = 2000
_MAX_CHAT_CHARS = 500

# Tools whose output triggers a summary turn
_FETCH_TOOLS = {"fetch_newsletter", "fetch_listing_article", "read_user_article"}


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


@dataclass
class MarkdownResult:
    """Result from markdown leakage check."""

    score: float
    high_impact: list[str]  # headers, code fences, links, tables — broken in TTS
    low_impact: list[
        str
    ]  # bold, inline code, bullets — minor or handled by speech rules


def check_markdown_leakage(
    turns: list[TurnRow],
) -> MarkdownResult:
    """Check that assistant turns don't contain markdown syntax.

    Voice output should be plain spoken text. Violations are split by severity:
    - high_impact: TTS reads symbols aloud or produces broken output
      (headers, code fences, links, tables, horizontal rules)
    - low_impact: minor or already handled by speech replacement rules
      (bold, inline code, bullets)

    Score is based on high-impact violations only. Low-impact violations
    are reported for awareness but don't affect the score.
    """
    assistant_turns = [t for t in turns if t.role == "assistant"]
    if not assistant_turns:
        return MarkdownResult(score=1.0, high_impact=[], low_impact=[])

    high_violations = []
    low_violations = []
    turns_with_high_impact = set()

    for turn in assistant_turns:
        for pattern, label in _HIGH_IMPACT_PATTERNS:
            match = pattern.search(turn.content)
            if match:
                high_violations.append(
                    f"[{label}] Turn at {turn.timestamp}: "
                    f'"{match.group()[:40]}" '
                    f"in: {turn.content[:60]}..."
                )
                turns_with_high_impact.add(turn.id)
                break  # One high-impact per turn is enough

        for pattern, label in _LOW_IMPACT_PATTERNS:
            match = pattern.search(turn.content)
            if match:
                low_violations.append(
                    f"[{label}] Turn at {turn.timestamp}: "
                    f'"{match.group()[:40]}" '
                    f"in: {turn.content[:60]}..."
                )
                break

    # Score based on high-impact only
    clean_count = len(assistant_turns) - len(turns_with_high_impact)
    score = clean_count / len(assistant_turns)
    return MarkdownResult(
        score=score, high_impact=high_violations, low_impact=low_violations
    )


def _is_summary_turn(turn: TurnRow, turns: list[TurnRow]) -> bool:
    """Check if an assistant turn directly follows a fetch tool call.

    A turn is a summary if the most recent non-assistant turn before it
    is a fetch tool_call. If a user message appears between the fetch
    and this assistant turn, it's a new conversational turn (chat).
    """
    preceding = [t for t in turns if t.timestamp < turn.timestamp]
    if not preceding:
        return False
    # Walk backward to find the most recent non-assistant turn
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
