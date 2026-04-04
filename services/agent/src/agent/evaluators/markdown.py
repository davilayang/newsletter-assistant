# services/agent/src/agent/evaluators/markdown.py
"""Markdown leakage evaluator.

Checks that assistant speech turns don't contain markdown syntax.
Violations split by TTS impact:
  - high_impact: headers, code fences, links, tables — TTS reads symbols aloud
  - low_impact: bold, inline code, bullets — minor or handled by speech rules
"""

import re

from dataclasses import dataclass

from knowledge.session_store import TurnRow

# High-impact: TTS reads symbols aloud or produces broken output.
_HIGH_IMPACT_PATTERNS = [
    (re.compile(r"^#{1,6}\s", re.MULTILINE), "header"),
    (re.compile(r"```"), "code fence"),
    (re.compile(r"\[.+?\]\(.+?\)"), "link"),
    (re.compile(r"\|.+?\|"), "table"),
    (re.compile(r"^---+$", re.MULTILINE), "horizontal rule"),
]

# Low-impact: sounds acceptable or handled by speech replacement rules.
_LOW_IMPACT_PATTERNS = [
    (re.compile(r"\*\*.+?\*\*"), "bold"),
    (re.compile(r"`.+?`"), "inline code"),
    (re.compile(r"^\s*[-*]\s", re.MULTILINE), "bullet list"),
    # Numbered lists (1. 2. 3.) sound natural in speech — not flagged
]


@dataclass
class MarkdownResult:
    """Result from markdown leakage check."""

    score: float
    high_impact: list[str]  # headers, code fences, links, tables — broken in TTS
    low_impact: list[
        str
    ]  # bold, inline code, bullets — minor or handled by speech rules


def check_markdown_leakage(turns: list[TurnRow]) -> MarkdownResult:
    """Check that assistant turns don't contain markdown syntax.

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
                break

        for pattern, label in _LOW_IMPACT_PATTERNS:
            match = pattern.search(turn.content)
            if match:
                low_violations.append(
                    f"[{label}] Turn at {turn.timestamp}: "
                    f'"{match.group()[:40]}" '
                    f"in: {turn.content[:60]}..."
                )
                break

    clean_count = len(assistant_turns) - len(turns_with_high_impact)
    score = clean_count / len(assistant_turns)
    return MarkdownResult(
        score=score, high_impact=high_violations, low_impact=low_violations
    )
