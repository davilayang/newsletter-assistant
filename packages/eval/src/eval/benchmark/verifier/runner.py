from pathlib import Path

from agent.tools.grounding import GroundedAnswer, classify_outcome, verify_grounding

from .._common import load_golden
from .schema import ItemScore, VerifierEvalReport, VerifierItem


def load_verifier_golden(path: Path) -> list[VerifierItem]:
    return load_golden(path, VerifierItem)


def score_item(
    item: VerifierItem, answer: GroundedAnswer, units: list[str]
) -> ItemScore:
    outcome = classify_outcome(verify_grounding(answer, units))
    counts = item.split != "layer1_gap"  # layer1_gap is a behaviour-lock, not a rate
    return ItemScore(
        content_id=item.content_id,
        question=item.question,
        split=item.split,
        expect=item.expect,
        outcome=outcome,
        matched_expectation=outcome == item.expect,
        is_over_refusal=counts and item.expect == "grounded" and outcome != "grounded",
        is_refusal_miss=counts and item.expect == "refuse" and outcome != "refuse",
    )


def _rate(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def aggregate(scores: list[ItemScore]) -> VerifierEvalReport:
    rated = [s for s in scores if s.split != "layer1_gap"]
    return VerifierEvalReport(
        over_refusal_rate=_rate(
            sum(s.is_over_refusal for s in rated),
            sum(s.expect == "grounded" for s in rated),
        ),
        refusal_miss_rate=_rate(
            sum(s.is_refusal_miss for s in rated),
            sum(s.expect == "refuse" for s in rated),
        ),
        per_item=scores,
    )
