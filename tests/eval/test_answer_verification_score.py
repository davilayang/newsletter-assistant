"""Pure aggregation + claim-extraction for the post-session answer-verification
scores.

Given per-claim judge verdicts + per-call structural stats for one session,
produce the Langfuse trust scores. The judge LLM call + core_llm_calls read
are I/O, exercised separately; this covers the deterministic aggregation and
the pure row→claims extraction.
"""

import json

from types import SimpleNamespace

from eval.session_scores.answer_verification import (
    _claims_from_rows,
    aggregate_verification,
)


def _row(claims: list[tuple[str, list[int]]], units_n=5, rendered="clean answer"):
    # Fake a core_llm_calls row: content = the numbered source, output = the
    # ContentAnswer JSON, instruction = the question-bearing instruction.
    content = "\n".join(f"[{i}] unit{i}" for i in range(units_n))
    answer = {
        "claims": [{"text": t, "cited_indices": c} for t, c in claims],
        "rendered_answer": rendered,
    }
    return SimpleNamespace(
        output=json.dumps(answer), content=content, instruction="ctx\n\nQuestion: q"
    )


def test_structural_covers_all_claims_past_the_judge_cap():
    # 65 claims; the 65th is uncited (structurally dirty). The 60-claim cap is a
    # judge-COST guard, not a structural crop — structural must still see the
    # dirty late claim. (Regression for the truncate-before-structural bug.)
    claims = [("c", [0]) for _ in range(64)] + [("late dirty", [])]
    packets, structural = _claims_from_rows([_row(claims)])
    assert len(structural) == 65
    assert structural[64] is False  # the late uncited claim is flagged
    assert len(packets) == 65  # extraction does not cap; the caller caps judging


def test_packet_matches_calibration_builder():
    # The judge was calibrated on label_io.build_labeling_packet's exact shape;
    # the prod scorer reuses its own _packet (it holds a pre-numbered source
    # string, not a units list). If the two ever drift, the calibrated
    # leak-recall silently stops transferring — this locks them byte-identical.
    from core.grounding_format import format_numbered_source
    from eval.grader_validation.claim_faithfulness.label_io import (
        build_labeling_packet,
    )
    from eval.session_scores.answer_verification import _packet

    units = ["First unit.", "Second unit."]
    numbered = format_numbered_source(units)  # what prod persists as row.content
    assert _packet("a claim", "the question", numbered) == build_labeling_packet(
        {"claim_text": "a claim"}, "the question", units
    )


def test_fabrication_free_is_one_minus_reject_rate():
    # 4 claims all judged, 1 `reject` (fabrication) → headline 3/4; full coverage.
    verdicts = ["ground", "ground", "hedge", "reject"]
    scores = aggregate_verification(verdicts, structural_clean=[True] * 4)
    assert scores["answer_fabrication_free"] == 0.75
    assert scores["answer_judged_coverage"] == 1.0


def test_headline_suppressed_below_coverage_floor():
    # 10 claims but only 3 got a judge verdict (partial outage) → coverage 0.3.
    # Post coverage so the outage is visible, but NOT the fabrication headline —
    # a "fraction not fabricated" over 30% of claims would mislead the trend.
    scores = aggregate_verification(["ground", "ground", "reject"], [True] * 10)
    assert scores["answer_judged_coverage"] == 0.3
    assert "answer_fabrication_free" not in scores
    assert scores["answer_structural_integrity"] == 1.0


def test_structural_integrity_is_clean_rate():
    # 4 claims, 1 with a structural flaw (uncited/dangling/marker-leak) → 3/4.
    scores = aggregate_verification(["ground"] * 4, [True, True, False, True])
    assert scores["answer_structural_integrity"] == 0.75


def test_empty_session_posts_nothing():
    # No claims at all → emit no scores (a zero-call session must not dilute the
    # dashboard mean with a fake perfect 1.0).
    assert aggregate_verification([], structural_clean=[]) == {}


def test_judge_outage_posts_structural_and_zero_coverage():
    # 2 claims exist but every judge call failed (verdicts empty): the
    # deterministic structural score still posts, coverage is 0, and the
    # fabrication headline is omitted (never faked from an empty verdict set).
    scores = aggregate_verification([], structural_clean=[True, False])
    assert scores == {
        "answer_structural_integrity": 0.5,
        "answer_judged_coverage": 0.0,
    }


def test_cap_hit_reads_as_full_coverage_not_outage():
    # 100 claims but only the first 60 were submitted to the judge (per-session
    # cap), all 60 judged fine → coverage is over the 60 submitted, not 100, so
    # a capped session reads fully-covered and keeps its fabrication headline.
    scores = aggregate_verification(["ground"] * 60, [True] * 100, n_submitted=60)
    assert scores["answer_judged_coverage"] == 1.0
    assert scores["answer_fabrication_free"] == 1.0
    assert scores["answer_structural_integrity"] == 1.0
