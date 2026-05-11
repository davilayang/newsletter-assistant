"""Unit tests for the extraction-prompt eval scaffolding (deterministic parts only)."""

from __future__ import annotations

from eval.benchmark.extraction.judges.base import (
    JUDGE_PROMPT_VERSIONS,
    build_user_message,
    get_judge_system_prompt,
    length_normalize,
    parse_failure_verdict,
    parse_judge_response,
)
from eval.benchmark.extraction.prompts import PROMPT_LABELS, get_prompt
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


# ---------- length normalization ----------


def test_length_normalize_same_length_is_noop() -> None:
    x = "abc\n\ndef"
    y = "ghi\n\njkl"
    assert length_normalize(x, y) == (x, y)


def test_length_normalize_truncates_longer_at_paragraph_boundary() -> None:
    """Longer extraction is cut at the nearest \\n\\n boundary within the target length."""
    x = "para one body text.\n\npara two body text.\n\npara three body text."
    y = "short."
    x_out, y_out = length_normalize(x, y)
    assert y_out == y, "shorter side must not be modified"
    assert x_out.endswith("[TRUNCATED for length parity]")
    # Should cut at a paragraph boundary, not mid-sentence.
    assert "\n\n[TRUNCATED" in x_out


def test_length_normalize_hard_truncates_when_no_boundary() -> None:
    """If no \\n\\n exists in the last 30% of the target window, fall back to hard truncate."""
    x = "a" * 200  # no paragraph breaks at all
    y = "a" * 20
    x_out, y_out = length_normalize(x, y)
    assert y_out == y
    assert x_out.endswith("[TRUNCATED for length parity]")
    # Body before the marker should be ~target length (20 chars).
    body = x_out.split("\n\n[TRUNCATED")[0]
    assert len(body) <= 20


def test_length_normalize_preserves_orientation_when_y_is_longer() -> None:
    """The argument that started longer is the one that ends truncated, not the other way around."""
    x = "short."
    y = "para one.\n\npara two.\n\npara three body text long enough to dominate."
    x_out, y_out = length_normalize(x, y)
    assert x_out == x
    assert y_out.endswith("[TRUNCATED for length parity]")


def test_build_user_message_applies_length_normalization() -> None:
    """build_user_message runs length_normalize internally — the longer extraction shows the marker."""
    source = "doesn't matter"
    x = "long extraction.\n\nwith multiple paragraphs.\n\nand more content here."
    y = "short."
    msg = build_user_message(source, x, y)
    assert "[TRUNCATED for length parity]" in msg
    assert "EXTRACTION X (ALPHA)" in msg
    assert "EXTRACTION Y (BETA)" in msg
    # The new framing line that breaks ordinal-position bias:
    assert "order does not imply rank" in msg


# ---------- reasoning field (chain-of-thought) ----------


def test_parse_judge_response_with_reasoning_field() -> None:
    """The new `reasoning` field round-trips through JudgeVerdict."""
    raw = (
        '{"reasoning": "Both extractions cover the host and guest names, '
        'but X cites a specific 42% benchmark mentioned at minute 14 while Y does not.", '
        '"winner": "X", "confidence": "high", '
        '"reasons_for_winner": ["specific number"], '
        '"reasons_against_loser": [], "loser_strengths_worth_keeping": []}'
    )
    v = parse_judge_response("test-judge", raw)
    assert v.winner == "X"
    assert "42% benchmark" in v.reasoning


def test_parse_judge_response_without_reasoning_field_still_parses() -> None:
    """Backward-compat: old result JSONs lack `reasoning` — must still parse with empty default."""
    raw = (
        '{"winner": "Y", "confidence": "medium", '
        '"reasons_for_winner": ["leaner"], '
        '"reasons_against_loser": ["padded"], '
        '"loser_strengths_worth_keeping": []}'
    )
    v = parse_judge_response("test-judge", raw)
    assert v.winner == "Y"
    assert v.reasoning == ""


# ---------- file-based prompt + judge prompt loaders ----------


def test_prompt_loader_discovers_candidates_and_current() -> None:
    """PROMPT_LABELS exposes the production prompt + every candidate file."""
    assert "current" in PROMPT_LABELS
    assert "candidate_v1" in PROMPT_LABELS
    assert "candidate_v2" in PROMPT_LABELS
    assert "candidate_v3" in PROMPT_LABELS


def test_prompt_loader_reads_candidate_v3_with_f14_change() -> None:
    """candidate_v3 must NOT have the 'Content type:' output echo (F14)."""
    text = get_prompt("candidate_v3")
    # The output schema-introducing line is now '(emit all 4)' — content_type was dropped.
    assert "emit all 4" in text
    # The instructional sentence describing the routing tag (which IS still used internally) survives:
    assert "[content_type:" in text
    # But no output section requesting the echo back as "Content type: ..."
    assert "Content type: One word" not in text


def test_prompt_loader_strips_design_notes_header() -> None:
    """Markdown header section before the `---` HR must NOT reach the LLM."""
    text = get_prompt("candidate_v3")
    # Loaded prompt body starts with "You extract...", not with the markdown header.
    assert text.startswith("You extract structured information")
    # No "F14" mentions — that's design notes only.
    assert "F14" not in text
    # No HR — that's the separator, stripped along with what's above it.
    assert "\n---\n" not in text


def test_judge_loader_strips_design_notes_header() -> None:
    """Same convention for judge prompts — markdown notes never reach the LLM."""
    text = get_judge_system_prompt("v2")
    # Body starts with "You are evaluating", not with the markdown header
    assert text.startswith("You are evaluating two competing extraction summaries")
    # No "F15" mention — that's design notes only.
    assert "F15" not in text


def test_prompt_loader_unknown_label_raises() -> None:
    import pytest

    with pytest.raises(KeyError):
        get_prompt("candidate_v999")


def test_judge_prompt_versions_discovers_both() -> None:
    """JUDGE_PROMPT_VERSIONS exposes every judge_<v>.txt file under system_prompts/."""
    assert "v1" in JUDGE_PROMPT_VERSIONS
    assert "v2" in JUDGE_PROMPT_VERSIONS


def test_judge_v2_has_user_value_rubric_structure() -> None:
    """v2 must contain the user-value question structure (F15), not the v1 proxy tiebreakers."""
    text = get_judge_system_prompt("v2")
    assert "RECALL FITNESS" in text  # Q1 marker
    assert "FIRST-ENCOUNTER HOOK" in text  # Q2 marker
    assert "MULTI-TURN FITNESS" in text  # Q3 marker
    # The v1 proxy "TIEBREAKERS" header is replaced by user-value questions in v2:
    assert "TIEBREAKERS (rank in this order" not in text


def test_judge_v1_preserves_engine_v2_rubric() -> None:
    """v1 file MUST preserve the 0.20.3 rubric (disqualifier + 4 proxy tiebreakers)."""
    text = get_judge_system_prompt("v1")
    assert "DISQUALIFIERS" in text
    assert "TIEBREAKERS (rank in this order" in text
    assert "Concrete, listener-phrased follow-up questions" in text


def test_judge_unknown_version_raises() -> None:
    import pytest

    with pytest.raises(KeyError):
        get_judge_system_prompt("v999")
