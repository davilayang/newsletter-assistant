"""Pure aggregation for the post-session answer-verification scores.

Given per-claim judge verdicts + per-call structural stats for one session,
produce the Langfuse trust scores. The judge LLM call + core_llm_calls read
are I/O, exercised separately; this covers the deterministic aggregation.
"""

from eval.session_scores.answer_verification import aggregate_verification


def test_groundedness_is_one_minus_reject_rate():
    # 4 claims, 1 judged `reject` (fabrication) → 3/4 grounded.
    verdicts = ["ground", "ground", "hedge", "reject"]
    scores = aggregate_verification(verdicts, structural_clean=[True] * 4)
    assert scores["answer_groundedness"] == 0.75


def test_structural_integrity_is_clean_rate():
    # 4 claims, 1 with a structural flaw (uncited/dangling/marker-leak) → 3/4.
    verdicts = ["ground"] * 4
    scores = aggregate_verification(
        verdicts, structural_clean=[True, True, False, True]
    )
    assert scores["answer_structural_integrity"] == 0.75


def test_empty_session_posts_nothing():
    # No claims to judge → emit no scores (a zero-call session must not dilute
    # the dashboard mean with a fake perfect 1.0).
    assert aggregate_verification([], structural_clean=[]) == {}


def test_judge_outage_still_posts_structural_only():
    # All judge calls failed (verdicts empty) but claims exist: the deterministic
    # structural score must still post; groundedness must be omitted (not faked).
    scores = aggregate_verification([], structural_clean=[True, False])
    assert scores == {"answer_structural_integrity": 0.5}
