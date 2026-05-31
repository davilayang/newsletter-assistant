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
from eval.benchmark.extraction.prompts import (
    PROMPT_LABELS,
    get_prompt,
    strip_design_notes,
)
from eval.benchmark.extraction.runner import _resolve_winner_variant, _summarise_ab
from eval.benchmark.extraction.schema import (
    ExtractionResult,
    GoldenItem,
    JudgeVerdict,
    ShapeTag,
)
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
#
# Tests below verify LOADER BEHAVIOUR (discovery, stripping, error handling).
# They deliberately do NOT assert specific prompt content — prompts iterate,
# loader contracts don't. Deprecating a candidate or rubric should not break
# these tests.


def teststrip_design_notes_keeps_only_body_after_separator() -> None:
    text = "# Design notes\n\nBlah blah.\n\n---\n\nReal prompt body.\n"
    assert strip_design_notes(text) == "Real prompt body.\n"


def teststrip_design_notes_returns_text_unchanged_when_no_separator() -> None:
    """A header-less prompt body must be returned verbatim."""
    text = "You extract structured information from articles.\n"
    assert strip_design_notes(text) == text


def teststrip_design_notes_only_splits_on_first_separator() -> None:
    """`---` on its own line inside the prompt body must NOT be stripped further."""
    text = "# Notes\n\n---\n\nBody line 1.\n\n---\n\nBody line 2.\n"
    assert strip_design_notes(text) == "Body line 1.\n\n---\n\nBody line 2.\n"


def teststrip_design_notes_ignores_inline_triple_dashes() -> None:
    """Only `\\n---\\n` counts as a separator — inline `---` (em-dash typography etc.) is body."""
    text = "Some body with a stretch — like this --- mid-sentence — and no real HR.\n"
    assert strip_design_notes(text) == text


def test_prompt_labels_include_current_and_at_least_one_candidate() -> None:
    """The production prompt is always discovered; at least one candidate exists."""
    assert "current" in PROMPT_LABELS
    candidates = [label for label in PROMPT_LABELS if label != "current"]
    assert len(candidates) >= 1


def test_every_discovered_prompt_loads_with_no_separator_leakage() -> None:
    """For every label, the loaded text is non-empty and contains no leading `---` HR."""
    for label in PROMPT_LABELS:
        text = get_prompt(label)
        assert text.strip(), f"{label} loaded empty"
        # If the file had a design-notes header, the separator must have been stripped.
        assert not text.startswith(
            "---\n"
        ), f"{label} did not strip its design-notes header"


def test_prompt_loader_unknown_label_raises() -> None:
    import pytest

    with pytest.raises(KeyError):
        get_prompt("candidate_v999")


def test_judge_prompt_versions_non_empty() -> None:
    """At least one judge rubric must be discoverable."""
    assert len(JUDGE_PROMPT_VERSIONS) >= 1


def test_every_discovered_judge_version_loads_with_no_separator_leakage() -> None:
    for version in JUDGE_PROMPT_VERSIONS:
        text = get_judge_system_prompt(version)
        assert text.strip(), f"judge_{version} loaded empty"
        assert not text.startswith("---\n"), f"judge_{version} did not strip its header"


def test_judge_unknown_version_raises() -> None:
    import pytest

    with pytest.raises(KeyError):
        get_judge_system_prompt("v999")


# ---------- cached_tokens schema fields (Phase 1 / Cycle 1.1) ----------


def test_extraction_result_carries_cached_tokens() -> None:
    r = ExtractionResult(
        content_id="x",
        prompt_label="v1",
        text="",
        input_tokens=100,
        output_tokens=10,
        duration_ms=1.0,
        model="gpt-4.1-mini",
        cached_tokens=42,
    )
    assert r.cached_tokens == 42


def test_extraction_result_defaults_cached_to_zero() -> None:
    r = ExtractionResult(
        content_id="x",
        prompt_label="v1",
        text="",
        input_tokens=100,
        output_tokens=10,
        duration_ms=1.0,
        model="gpt-4.1-mini",
    )
    assert r.cached_tokens == 0


def test_judge_verdict_carries_cached_tokens() -> None:
    v = JudgeVerdict(
        judge_id="gpt-4.1",
        winner="X",
        confidence="high",
        cached_tokens=77,
    )
    assert v.cached_tokens == 77


def test_judge_verdict_defaults_cached_to_zero() -> None:
    v = JudgeVerdict(judge_id="gpt-4.1", winner="tie", confidence="low")
    assert v.cached_tokens == 0
