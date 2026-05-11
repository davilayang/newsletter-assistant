"""Unit tests for the extraction-prompt eval scaffolding (deterministic parts only)."""

from __future__ import annotations

from eval.benchmark.extraction.judges.base import (
    parse_failure_verdict,
    parse_judge_response,
)
from eval.benchmark.extraction.runner import _resolve_winner_variant, _summarise_ab
from eval.benchmark.extraction.schema import GoldenItem, JudgeVerdict, ShapeTag
from eval.benchmark.extraction.scorers import adaptive_shape_score


def _golden(tags: list[ShapeTag]) -> GoldenItem:
    return GoldenItem(
        content_id="test::id",
        source_key="medium",
        split="dev",
        expected_shape_tags=tags,
    )


# ---------- adaptive_shape_score ----------


def test_adaptive_shape_score_perfect_when_all_present() -> None:
    item = _golden(
        [
            ShapeTag.HAS_MECHANISM,
            ShapeTag.HAS_ACTIONABLE_STEPS,
            ShapeTag.HAS_QUOTABLE_CONTENT,
            ShapeTag.HAS_QUANTITATIVE_CLAIMS,
            ShapeTag.HAS_CONCRETE_EXAMPLES,
        ]
    )
    extraction = (
        "Mechanism, method, or approach: do X then Y\n"
        "Actionable takeaways: try Z\n"
        "Notable quotes: 'foo'\n"
        "Key claims with supporting data: 42% improvement\n"
        "Concrete examples or use cases: Acme Corp uses this\n"
    )
    score, violations = adaptive_shape_score(extraction, item)
    assert score == 1.0
    assert violations == []


def test_adaptive_shape_score_penalises_missing_required() -> None:
    item = _golden([ShapeTag.HAS_MECHANISM, ShapeTag.HAS_ACTIONABLE_STEPS])
    extraction = "Notable quotes: 'foo'\n"  # nothing of what's expected
    score, violations = adaptive_shape_score(extraction, item)
    assert score < 1.0
    assert any("missing section for has_mechanism" in v for v in violations)
    assert any("missing section for has_actionable_steps" in v for v in violations)


def test_adaptive_shape_score_penalises_unexpected_present() -> None:
    item = _golden([])  # nothing should be present (e.g. pure news roundup)
    extraction = "Mechanism, method, or approach: spurious\n"
    score, violations = adaptive_shape_score(extraction, item)
    assert score < 1.0
    assert any("unexpected section for has_mechanism" in v for v in violations)


def test_adaptive_shape_score_treats_empty_section_as_skipped() -> None:
    """A header with no body is the model's "skip cleanly" pattern — must NOT count as present."""
    item = _golden([])
    extraction = "Mechanism, method, or approach:\n\nCore idea: ...\n"
    score, _ = adaptive_shape_score(extraction, item)
    assert score == 1.0


# ---------- runner aggregation ----------


def _verdict(judge_id: str, winner: str) -> JudgeVerdict:
    return JudgeVerdict(judge_id=judge_id, winner=winner, confidence="high")  # type: ignore[arg-type]


def test_resolve_winner_variant_handles_swapped_order() -> None:
    # If A played X and the judge picked X → A wins. If A played Y → B wins.
    assert _resolve_winner_variant(_verdict("j", "X"), x_is="A") == "A"
    assert _resolve_winner_variant(_verdict("j", "Y"), x_is="A") == "B"
    assert _resolve_winner_variant(_verdict("j", "X"), x_is="B") == "B"
    assert _resolve_winner_variant(_verdict("j", "Y"), x_is="B") == "A"
    assert _resolve_winner_variant(_verdict("j", "tie"), x_is="A") == "tie"


def test_summarise_ab_consistent_winner_only_when_both_orderings_agree() -> None:
    """Judge picks A in both orderings → A wins. Disagreement → tie (position bias)."""
    # Both orderings pick A: AB-run picks X, BA-run picks Y (since A plays Y in the swap).
    pairs = [(_verdict("j", "X"), _verdict("j", "Y"))]
    summary = _summarise_ab(
        content_id="c", a_label="a", b_label="b", judge_ids=["j"], swapped_pairs=pairs
    )
    assert summary.consistent_winner == "A"
    assert summary.a_wins == 1
    assert summary.b_wins == 0


def test_summarise_ab_marks_position_bias_as_tie() -> None:
    # Judge picks X in BOTH orderings — that's pure position bias, not a real winner.
    pairs = [(_verdict("j", "X"), _verdict("j", "X"))]
    summary = _summarise_ab(
        content_id="c", a_label="a", b_label="b", judge_ids=["j"], swapped_pairs=pairs
    )
    assert summary.consistent_winner == "tie"
    assert summary.ties == 1
    assert summary.a_wins == 0
    assert summary.b_wins == 0


def test_summarise_ab_marks_disagreement_across_judges_as_inconsistent() -> None:
    # Judge 1 says A wins consistently; judge 2 says B wins consistently.
    j1_pair = (_verdict("j1", "X"), _verdict("j1", "Y"))  # → A wins
    j2_pair = (_verdict("j2", "Y"), _verdict("j2", "X"))  # → B wins
    summary = _summarise_ab(
        content_id="c",
        a_label="a",
        b_label="b",
        judge_ids=["j1", "j2"],
        swapped_pairs=[j1_pair, j2_pair],
    )
    assert summary.consistent_winner == "inconsistent"
    assert summary.a_wins == 1
    assert summary.b_wins == 1


# ---------- judge response parsing (graceful degradation) ----------


def test_parse_judge_response_happy_path() -> None:
    raw = (
        '{"winner": "X", "confidence": "high", '
        '"reasons_for_winner": ["concrete examples"], '
        '"reasons_against_loser": ["thin"], '
        '"loser_strengths_worth_keeping": ["short"]}'
    )
    v = parse_judge_response("test-judge", raw)
    assert v.winner == "X"
    assert v.confidence == "high"
    assert v.judge_id == "test-judge"


def test_parse_judge_response_malformed_json_returns_tie() -> None:
    """A judge returning truncated / non-JSON output must not crash the run."""
    v = parse_judge_response("test-judge", '{"winner": "X", trun')
    assert v.winner == "tie"
    assert v.confidence == "low"
    assert any("parse_error" in r for r in v.reasons_for_winner)


def test_parse_judge_response_missing_required_field_returns_tie() -> None:
    """Schema-valid JSON missing required fields degrades to tie, not exception."""
    v = parse_judge_response("test-judge", '{"confidence": "high"}')  # missing winner
    assert v.winner == "tie"
    assert any("parse_error" in r for r in v.reasons_for_winner)


def test_parse_judge_response_invalid_winner_value_returns_tie() -> None:
    """A winner outside the X/Y/tie literal degrades cleanly."""
    v = parse_judge_response("test-judge", '{"winner": "Z", "confidence": "high"}')
    assert v.winner == "tie"
    assert any("parse_error" in r for r in v.reasons_for_winner)


def test_parse_failure_verdict_preserves_judge_id() -> None:
    """Failure verdicts still need the judge_id so audit trail is intact."""
    v = parse_failure_verdict("gpt-4.1", "sdk_error: timeout")
    assert v.judge_id == "gpt-4.1"
    assert v.winner == "tie"
    assert "sdk_error: timeout" in v.reasons_for_winner[0]
