from pathlib import Path

from agent.tools.grounding import (
    ContentAnswer,
    build_citable_units,
    compose_answer_instruction,
)
from core.grounding_format import format_numbered_source
from core.llm import call_structured

from eval._shared.common import load_golden, load_source

from .lexical_baseline import classify_outcome, render_verified_reply, verify_grounding
from .schema import ItemScore, VerifierEvalReport, VerifierItem


def load_verifier_golden(path: Path) -> list[VerifierItem]:
    return load_golden(path, VerifierItem)


def score_item(
    item: VerifierItem, answer: ContentAnswer, units: list[str]
) -> ItemScore:
    result = verify_grounding(answer, units)
    outcome = classify_outcome(result)
    # Score the ACTUAL spoken string (codex 2026-07-13), not just the class — a
    # grounded classification with an empty rendered_answer would speak nothing.
    spoken_valid = bool(render_verified_reply(answer, result).strip())
    counts = item.split != "layer1_gap"  # layer1_gap is a behaviour-lock, not a rate
    return ItemScore(
        content_id=item.content_id,
        question=item.question,
        split=item.split,
        expect=item.expect,
        outcome=outcome,
        spoken_valid=spoken_valid,
        matched_expectation=outcome == item.expect and spoken_valid,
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


async def run_one(item: VerifierItem, corpus_db: Path) -> ItemScore:
    """Run the real verifier flow for one item: load source → real sub-agent →
    verify_grounding → score. Uses the production sub-agent chain + the shared
    prompt composers, so it measures exactly what production ships."""
    content_md, _ = load_source(item.content_id, corpus_db)
    units = build_citable_units(content_md)
    numbered = format_numbered_source(units)
    instruction = compose_answer_instruction(item.question)
    answer, _ = await call_structured(
        content=numbered,
        instruction=instruction,
        schema=ContentAnswer,
        caller_name="verifier_eval",
    )
    return score_item(item, answer, units)


async def run_verifier_eval(
    items: list[VerifierItem], corpus_db: Path, *, require_full: bool = True
) -> VerifierEvalReport:
    """Run every item and aggregate. In gate mode (require_full=True) a content_id
    absent from the corpus is a hard error — a release gate must not go green on a
    partial corpus. In dev-convenience mode (require_full=False) absent items are
    skipped so a contributor can run on whatever content they have locally."""
    scores: list[ItemScore] = []
    for item in items:
        try:
            scores.append(await run_one(item, corpus_db))
        except (KeyError, ValueError) as exc:
            if require_full:
                raise RuntimeError(
                    f"gate mode: content unavailable for {item.content_id!r} ({exc}). "
                    "A release gate must not go green on a partial corpus — pull the "
                    "prod corpus snapshot or run with require_full=False for dev."
                ) from exc
    return aggregate(scores)
