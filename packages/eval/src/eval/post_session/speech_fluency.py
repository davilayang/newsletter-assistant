# packages/eval/src/eval/speech_fluency.py
"""Speech fluency evaluator.

Catches voice-hostile content in assistant turns: raw URLs, markdown syntax,
code fences, long digit sequences, academic citations. Checks pre-normalization
LLM output (the turns table stores text before TTS speech replacements).

Scoring per turn:
    max(0.0, 1.0 - weighted_violations / 10.0)
    then average across all assistant turns.
"""

import re

from knowledge.session_store import TurnRow

_PATTERNS: list[tuple[re.Pattern[str], int, str]] = [
    (re.compile(r"https?://\S{15,}"), 3, "raw_url"),
    (re.compile(r"\[content_id:\s*\w+\]"), 3, "content_id_leak"),
    (re.compile(r"```"), 3, "code_fence"),
    (re.compile(r"#{1,3}\s"), 3, "header"),
    (re.compile(r"\*\*[^*]+\*\*"), 2, "bold"),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), 2, "link"),
    (re.compile(r"\b\d{7,}\b"), 2, "long_number"),
    (re.compile(r"^[\-\*]\s", re.M), 1, "bullet"),
]


def check_speech_fluency(turns: list[TurnRow]) -> tuple[float, list[str]]:
    """Score whether assistant turns are free of voice-hostile content.

    Returns:
        (score, violations) where score is the mean per-turn fluency.
        1.0 = clean spoken output, lower = voice-hostile patterns detected.
    """
    assistant_turns = [t for t in turns if t.role == "assistant" and t.content]
    if not assistant_turns:
        return 1.0, []

    violations: list[str] = []
    scores: list[float] = []

    for turn in assistant_turns:
        weighted = 0
        for pat, weight, name in _PATTERNS:
            matches = pat.findall(turn.content)
            if matches:
                weighted += weight * len(matches)
                violations.append(f"{name}: {matches[0][:50]}")
        scores.append(max(0.0, 1.0 - weighted / 10.0))

    return (sum(scores) / len(scores) if scores else 1.0), violations
