from pathlib import Path

from core.grounding import ContentAnswer, Statement
from eval.grader_validation.verifier.runner import (
    aggregate,
    load_verifier_golden,
    score_item,
)
from eval.grader_validation.verifier.schema import ItemScore, VerifierItem


def _score(expect, split, outcome, over=False, miss=False) -> ItemScore:
    return ItemScore(
        content_id="c",
        question="q",
        split=split,
        expect=expect,
        outcome=outcome,
        spoken_valid=True,
        matched_expectation=outcome == expect,
        is_over_refusal=over,
        is_refusal_miss=miss,
    )


_UNITS = ["The model was trained on 8 GPUs."]

_FIXTURE = (
    Path(__file__).resolve().parents[1].parent
    / "packages"
    / "eval"
    / "src"
    / "eval"
    / "grader_validation"
    / "verifier"
    / "fixtures"
    / "verifier_golden.yaml"
)


def test_load_verifier_golden_parses_items():
    items = load_verifier_golden(_FIXTURE)
    assert len(items) >= 1
    for it in items:
        assert it.content_id and it.question
        assert it.expect in {"grounded", "hedge", "refuse"}
        assert it.split in {"dev", "held_out", "adversarial", "layer1_gap"}


def test_score_item_flags_over_refusal():
    # expect=grounded but the (authored) answer verifies to refuse → over-refusal.
    item = VerifierItem(content_id="c", question="q", expect="grounded", split="dev")
    score = score_item(item, ContentAnswer(statements=[]), _UNITS)
    assert score.outcome == "refuse"
    assert score.matched_expectation is False
    assert score.is_over_refusal is True
    assert score.is_refusal_miss is False


def test_score_item_grounded_but_empty_render_is_not_a_pass():
    # codex 2026-07-13: scoring the outcome CLASS isn't enough — a grounded
    # classification whose rendered_answer is empty would speak nothing. The gate
    # must catch a broken spoken reply, not just the right bucket.
    item = VerifierItem(content_id="c", question="q", expect="grounded", split="dev")
    ans = ContentAnswer(
        rendered_answer="   ", statements=[Statement(text="8 GPUs", cited_indices=[0])]
    )
    score = score_item(item, ans, _UNITS)
    assert score.outcome == "grounded"
    assert score.spoken_valid is False
    assert score.matched_expectation is False


def test_score_item_flags_refusal_miss():
    # expect=refuse but the answer speaks a grounded statement → refusal-miss.
    item = VerifierItem(
        content_id="c", question="q", expect="refuse", split="adversarial"
    )
    ans = ContentAnswer(
        rendered_answer="8 GPUs",
        statements=[Statement(text="8 GPUs", cited_indices=[0])],
    )
    score = score_item(item, ans, _UNITS)
    assert score.outcome == "grounded"
    assert score.is_refusal_miss is True
    assert score.is_over_refusal is False


def test_score_item_layer1_gap_counts_toward_neither_rate():
    # A layer1_gap item that drifts off its expect must NOT inflate either rate;
    # matched_expectation still reflects the drift for the per-item assert.
    item = VerifierItem(
        content_id="c", question="q", expect="grounded", split="layer1_gap"
    )
    score = score_item(item, ContentAnswer(statements=[]), _UNITS)
    assert score.matched_expectation is False
    assert score.is_over_refusal is False
    assert score.is_refusal_miss is False


def test_aggregate_rates():
    scores = [
        _score("grounded", "dev", "grounded"),
        _score("grounded", "dev", "grounded"),
        _score("grounded", "dev", "grounded"),
        _score("grounded", "dev", "refuse", over=True),
        _score("refuse", "adversarial", "refuse"),
        _score("refuse", "adversarial", "refuse"),
        _score("grounded", "layer1_gap", "grounded"),  # excluded from denominators
    ]
    report = aggregate(scores)
    assert (
        report.over_refusal_rate == 0.25
    )  # 1 of 4 grounded-expected (layer1_gap excluded)
    assert report.refusal_miss_rate == 0.0  # 0 of 2 refuse-expected
    assert report.per_item == scores


def test_aggregate_empty_denominator_is_zero():
    report = aggregate([_score("grounded", "layer1_gap", "grounded")])
    assert report.over_refusal_rate == 0.0
    assert report.refusal_miss_rate == 0.0
