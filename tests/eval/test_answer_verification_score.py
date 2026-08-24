"""Pure aggregation + statement-extraction for the post-session answer-verification
scores.

Given per-statement judge verdicts + per-call structural stats for one session,
produce the Langfuse trust scores. The judge LLM call + core_llm_calls read
are I/O, exercised separately; this covers the deterministic aggregation and
the pure row→statements extraction.
"""

import json
import logging

from types import SimpleNamespace

from eval.session_scores.answer_verification import (
    _statements_from_rows,
    aggregate_verification,
)


def _row(statements: list[tuple[str, list[int]]], units_n=5, rendered="clean answer"):
    # Fake a core_llm_calls row: content = the numbered source, output = the
    # ContentAnswer JSON, instruction = the question-bearing instruction.
    content = "\n".join(f"[{i}] unit{i}" for i in range(units_n))
    answer = {
        "statements": [{"text": t, "cited_indices": c} for t, c in statements],
        "rendered_answer": rendered,
    }
    return SimpleNamespace(
        output=json.dumps(answer), content=content, instruction="ctx\n\nQuestion: q"
    )


def test_structural_covers_all_claims_past_the_judge_cap():
    # 65 statements; the 65th is uncited (structurally dirty). The 60-statement cap is a
    # judge-COST guard, not a structural crop — structural must still see the
    # dirty late statement. (Regression for the truncate-before-structural bug.)
    statements = [("c", [0]) for _ in range(64)] + [("late dirty", [])]
    packets, structural = _statements_from_rows([_row(statements)])
    assert len(structural) == 65
    assert structural[64] is False  # the late uncited statement is flagged
    assert len(packets) == 65  # extraction does not cap; the caller caps judging


def test_packet_matches_calibration_builder():
    # The judge was calibrated on label_io.build_labeling_packet's exact shape;
    # the prod scorer reuses its own _packet (it holds a pre-numbered source
    # string, not a units list). If the two ever drift, the calibrated
    # leak-recall silently stops transferring — this locks them byte-identical.
    from core.grounding_format import format_numbered_source
    from eval.grader_validation.statement_faithfulness.label_io import (
        build_labeling_packet,
    )
    from eval.session_scores.answer_verification import _packet

    units = ["First unit.", "Second unit."]
    numbered = format_numbered_source(units)  # what prod persists as row.content
    assert _packet("a statement", "the question", numbered) == build_labeling_packet(
        {"statement_text": "a statement"}, "the question", units
    )


def test_the_headline_posts_as_the_evidence_grounded_holder():
    # 4 statements all judged, 1 `reject` (fabrication) → 3/4, posted under the
    # surface-neutral holder name rather than the old answer_-prefixed one.
    verdicts = ["ground", "ground", "hedge", "reject"]
    scores = aggregate_verification(verdicts, structural_clean=[True] * 4)
    assert scores["evidence_grounded"] == 0.75


def test_a_partial_outage_logs_at_error_instead_of_posting_a_coverage_score(caplog):
    # 10 statements but only 3 got a judge verdict → 0.3 coverage, under the 0.8
    # floor. Coverage is no longer its own Langfuse tile (the holder model puts
    # outage handling in suppression, not on the board), so the ONLY remaining
    # signal that measurement failed is an error-level log naming the shortfall.
    with caplog.at_level(logging.ERROR):
        scores = aggregate_verification(
            ["ground", "ground", "reject"], [True] * 10, session_id="newsletter-abc123"
        )
    assert "evidence_grounded" not in scores
    assert "answer_judged_coverage" not in scores
    assert scores["answer_structural_integrity"] == 1.0
    assert "3 of 10" in caplog.text
    # Identity, so the log finds the session — the outage policy requires it and
    # nothing else records which session lost its holder.
    assert "newsletter-abc123" in caplog.text


def test_a_shortfall_that_does_not_suppress_still_logs_at_warning(caplog):
    # 10 statements, 9 judged → 0.9 coverage: over the 0.8 floor, so the holder
    # posts as normal. Nothing suppressed means the error path never fires, so
    # without this warning a statement silently lost its verdict and NO surface
    # anywhere records it — the band between the floor and full coverage was
    # the one thing the retired answer_judged_coverage score still saw.
    with caplog.at_level(logging.WARNING):
        scores = aggregate_verification(
            ["ground"] * 9, [True] * 10, session_id="newsletter-abc123"
        )
    assert scores["evidence_grounded"] == 1.0
    assert "9 of 10" in caplog.text
    assert "newsletter-abc123" in caplog.text


def test_full_coverage_logs_nothing():
    # The warning must fire on a shortfall, not on every healthy session.
    import logging as _logging

    logger = _logging.getLogger("eval.session_scores.answer_verification")
    records = []
    handler = _logging.Handler()
    handler.emit = records.append
    logger.addHandler(handler)
    try:
        aggregate_verification(["ground"] * 4, [True] * 4)
    finally:
        logger.removeHandler(handler)
    assert records == []


def test_structural_integrity_is_clean_rate():
    # 4 statements, 1 with a structural flaw (uncited/dangling/marker-leak) → 3/4.
    scores = aggregate_verification(["ground"] * 4, [True, True, False, True])
    assert scores["answer_structural_integrity"] == 0.75


def test_empty_session_posts_nothing():
    # No statements at all → emit no scores (a zero-call session must not dilute the
    # dashboard mean with a fake perfect 1.0).
    assert aggregate_verification([], structural_clean=[]) == {}


def test_a_total_outage_still_posts_the_deterministic_score():
    # 2 statements exist but every judge call failed (verdicts empty): the
    # deterministic structural score still posts — it needs no judge — while the
    # holder is omitted rather than faked from an empty verdict set.
    scores = aggregate_verification([], structural_clean=[True, False])
    assert scores == {"answer_structural_integrity": 0.5}


def test_cap_hit_reads_as_full_coverage_not_outage():
    # 100 statements but only the first 60 were submitted to the judge (per-session
    # cap), all 60 judged fine → coverage is over the 60 submitted, not 100, so
    # a capped session reads fully-covered and keeps its fabrication headline.
    scores = aggregate_verification(["ground"] * 60, [True] * 100, n_submitted=60)
    assert scores["evidence_grounded"] == 1.0
    assert scores["answer_structural_integrity"] == 1.0
