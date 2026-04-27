# packages/eval/src/eval/context_pressure.py
"""Context pressure evaluator.

Compares average response length in the first half of a session vs the second
half. Detects verbosity creep as the ChatContext accumulates tokens.

Score = max(0.0, 1.0 - growth_rate)
where growth_rate = (second_half_avg - first_half_avg) / first_half_avg

A score of 1.0 means no growth (or responses got shorter).
A score of 0.5 means responses doubled in length.
"""

from knowledge.session_store import TurnRow


def check_context_pressure(turns: list[TurnRow]) -> tuple[float, list[str]]:
    """Score whether assistant responses grow longer as the session progresses.

    Requires at least 4 assistant turns to be meaningful. Returns 1.0 for
    short sessions.

    Returns:
        (score, violations) where score = max(0.0, 1.0 - growth_rate).
    """
    assistant_turns = [
        t for t in turns if t.role == "assistant" and len(t.content) > 20
    ]
    if len(assistant_turns) < 4:
        return 1.0, []

    mid = len(assistant_turns) // 2
    first_avg = sum(len(t.content) for t in assistant_turns[:mid]) / mid
    second_avg = sum(len(t.content) for t in assistant_turns[mid:]) / (
        len(assistant_turns) - mid
    )

    if second_avg <= first_avg:
        return 1.0, []

    growth = (second_avg - first_avg) / first_avg
    score = max(0.0, 1.0 - growth)
    violations: list[str] = []
    if growth > 0.3:
        violations.append(
            f"Response length grew {growth:.0%} "
            f"({first_avg:.0f} → {second_avg:.0f} chars)"
        )
    return score, violations
