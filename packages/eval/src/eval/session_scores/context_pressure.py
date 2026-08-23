# packages/eval/src/eval/session_scores/context_pressure.py
"""Context pressure evaluator.

WHY: LLMs tend to generate longer responses as the conversation context grows.
This "verbosity creep" happens because the model mirrors the increasing volume
of prior turns — more context in, more tokens out. In a voice assistant this
degrades UX: the user has to listen to progressively longer answers for the
same type of question. Production data confirmed 24% response length growth
in the second half of sessions (454 → 565 avg chars).

HOW: Compares average assistant response length in the first half of the
session vs the second half. If responses grow, the score decreases
proportionally. This pinpoints when to trim the ChatContext sliding window
or cap max_tokens on LLM calls.

Score = max(0.0, 1.0 - growth_rate)
where growth_rate = (second_half_avg - first_half_avg) / first_half_avg

A score of 1.0 means no growth (or responses got shorter).
A score of 0.7 means 30% growth (acceptable).
A score of 0.5 means responses doubled in length (needs attention).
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
