# packages/eval/src/eval/merge_gates/session_summary/session_summary_compliance.py
"""Session summary compliance evaluator.

Sole contract check for the post-session summariser prompt family
(core/prompts/session_summary/); unit-test-run, not posted to Langfuse.

Checks post-session summaries against the 5 constraints in session_summary.txt:
  1. No banned openers ("The user", "The conversation", "During", "This session")
  2. No temporal self-references ("today", "this session", "just now")
  3. No markdown (headers, bold, bullets)
  4. Word count: 80-150 words (trivial sessions with <6 turns: max 2 sentences)
  5. No routine action mentions ("saved a note", "indexed")

Score = checks_passed / 5.
"""

import re

_BANNED_OPENERS = re.compile(r"^(The user|The conversation|During|This session)", re.I)
_TEMPORAL = re.compile(r"\b(today|this session|just now|earlier|a moment ago)\b", re.I)
_MARKDOWN = re.compile(r"(^#{1,6}\s|\*{1,2}[^*]+\*{1,2}|^\s*[-*]\s)", re.M)
_ROUTINE = re.compile(r"\b(saved? (?:a )?note|indexed)\b", re.I)


def check_session_summary_compliance(
    summary: str | None, turn_count: int
) -> tuple[float, list[str]]:
    """Score whether the session summary follows prompt constraints.

    Args:
        summary: The generated session summary text, or None.
        turn_count: Total number of turns in the session (for trivial detection).

    Returns:
        (score, violations) where score is checks_passed / 5.
        Returns 1.0 for empty/missing summaries (nothing to evaluate).
    """
    if not summary or not summary.strip():
        return 1.0, []

    violations: list[str] = []
    checks: list[bool] = []

    # 1. Banned openers
    ok = not _BANNED_OPENERS.search(summary)
    checks.append(ok)
    if not ok:
        violations.append(f"Banned opener: {summary[:40]}...")

    # 2. No temporal self-references
    ok = not _TEMPORAL.search(summary)
    checks.append(ok)
    if not ok:
        violations.append("Temporal self-reference")

    # 3. No markdown
    ok = not _MARKDOWN.search(summary)
    checks.append(ok)
    if not ok:
        violations.append("Markdown in summary")

    # 4. Word count (trivial sessions: max 2 sentences)
    words = len(summary.split())
    if turn_count < 6:
        ok = len(re.split(r"[.!?]+\s+", summary.strip())) <= 2
    else:
        ok = 80 <= words <= 150
    checks.append(ok)
    if not ok:
        violations.append(f"Word count {words} (turn_count={turn_count})")

    # 5. No routine actions
    ok = not _ROUTINE.search(summary)
    checks.append(ok)
    if not ok:
        violations.append("Routine action mentioned")

    return sum(checks) / len(checks), violations
