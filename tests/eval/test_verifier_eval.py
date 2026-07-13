from pathlib import Path

from agent.tools.grounding import Claim, GroundedAnswer
from eval.benchmark.verifier.runner import load_verifier_golden, score_item
from eval.benchmark.verifier.schema import VerifierItem

_UNITS = ["The model was trained on 8 GPUs."]

_FIXTURE = (
    Path(__file__).resolve().parents[1].parent
    / "packages"
    / "eval"
    / "src"
    / "eval"
    / "benchmark"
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
    score = score_item(item, GroundedAnswer(claims=[]), _UNITS)
    assert score.outcome == "refuse"
    assert score.matched_expectation is False
    assert score.is_over_refusal is True
    assert score.is_refusal_miss is False


def test_score_item_flags_refusal_miss():
    # expect=refuse but the answer speaks a grounded claim → refusal-miss.
    item = VerifierItem(
        content_id="c", question="q", expect="refuse", split="adversarial"
    )
    ans = GroundedAnswer(
        rendered_answer="8 GPUs", claims=[Claim(text="8 GPUs", cited_indices=[0])]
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
    score = score_item(item, GroundedAnswer(claims=[]), _UNITS)
    assert score.matched_expectation is False
    assert score.is_over_refusal is False
    assert score.is_refusal_miss is False
