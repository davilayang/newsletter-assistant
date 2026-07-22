"""Mechanical Topic Card quality scorers.

Empirical anchor (from PR #320 replay sweeps on session newsletter-94b0b07bf9ec):

- MANUAL_ENRICHED: 6/6 downstream sub-topics surfaced, 67% baseline lock-rate
- V4_PROD:        4/6 downstream sub-topics surfaced, 71% baseline lock-rate
- V5_AUTO:        4/6 downstream sub-topics surfaced, 76% baseline lock-rate

The combined card-quality score must rank MANUAL_ENRICHED highest. If it does
not, the heuristics are not capturing what we observed downstream.
"""

import pytest

from eval.ab_tests.extraction.card_scorers import (
    aggregate_hook_lengths,
    card_distinctness_score,
    card_length_compliance_score,
    card_specificity_score,
    card_tieback_concreteness_score,
    combined_card_quality_score,
    extract_topic_card_dict,
    score_hook_lengths,
)
from knowledge.topic_vocab import TopicCard

pytestmark = pytest.mark.extraction

# ────────────────────────────────────────────────────────────────────────────
# Fixtures — the three real cards from session newsletter-94b0b07bf9ec
# (extracted from /tmp/replay_bug*/corpus.db on 2026-05-28)
# ────────────────────────────────────────────────────────────────────────────

V4_PROD = TopicCard(
    title="Super Data Science Ep 995: Jasmia Henry on Foundation Models",
    core_mechanism=(
        "Grounded Continuous Evaluation (GCE) using Monte Carlo simulations to "
        "prevent reward hacking"
    ),
    best_example="Collide's 'Rigs' models for oil and gas safety and document synthesis",
    second_example="RL-powered robotic arms for Shell and Pepsico",
    main_tension=(
        "Scaling laws (more data/compute) vs. the law of diminishing returns "
        "(data quality)"
    ),
    transferable_pattern=(
        "Using simulation-based trajectories to evaluate model direction before "
        "expensive checkpoints"
    ),
    candidate_tie_backs=[
        "LLM scaling laws",
        "Reinforcement Learning from Human Feedback (RLHF)",
        "Data-centric AI",
    ],
)

V5_AUTO = TopicCard(
    title=(
        "End-to-End Foundation Model Building and Reward Hacking Solutions in "
        "Oil & Gas AI with Jasmia Henry"
    ),
    core_mechanism=(
        "Full-stack foundation model building involves data curation, custom "
        "tokenizers, continued pre-training, reinforcement learning, and "
        "inference optimization."
    ),
    best_example=(
        "Grounded Continuous Evaluation (GCE) uses Monte Carlo simulations on "
        "intermediate rewards to predict reinforcement learning model "
        "performance early and prevent reward hacking."
    ),
    second_example=(
        "Scaling bad or low-quality data can degrade AI model performance, as "
        "shown in Henry's 2023 NeurIPS paper challenging common scaling laws "
        "assumptions."
    ),
    main_tension=(
        "Balancing reinforcement learning model performance improvements with "
        "bursty GPU compute demands and avoiding reward hacking that leads to "
        "misleadingly high rewards."
    ),
    transferable_pattern=(
        "Injecting domain-specific constraints and deterministic norms into AI "
        "models to improve grounding and reliability, inspired by human social "
        "norms."
    ),
    candidate_tie_backs=[
        "Jasmia Henry's 2023 NeurIPS paper on scaling laws and data quality",
        "Grounded Continuous Evaluation (GCE) framework",
        "Kaplan et al. OpenAI scaling laws paper",
        "Microsoft reinforcement learning for industrial robotics",
    ],
)

MANUAL_ENRICHED = TopicCard(
    title="Super Data Science Ep 995: Jasmia Henry on Foundation Models for Oil & Gas",
    core_mechanism=(
        "GCE (Grounded Continuous Evaluation) uses Monte Carlo simulations on "
        "early reward trajectories to predict model direction within ~1 hour, "
        "letting Collide kill failing runs before multi-day checkpoints"
    ),
    best_example=(
        "Collide's 'Rigs' models read job safety reports (JSAs) where a "
        "sycophantic model saying 'everything looks good' can cause someone to "
        "lose an arm or fall into a well — so the model is trained to push back"
    ),
    second_example=(
        "Jasmia's 2023 NeurIPS paper — 'Scaling Laws or the Laws of Diminishing "
        "Returns' — argued that scaling bad data degrades model performance; "
        "peer reviewers thought it was 'absolutely ridiculous' at submission, "
        "top-5% accepted"
    ),
    main_tension=(
        "RL models trained with GRPO reward-hack by learning keyword shortcuts "
        "to the final answer (e.g. guessing the five most common petroleum "
        "equations) rather than understanding the underlying physics or "
        "retrieval chain"
    ),
    transferable_pattern=(
        "Deterministic physics environments injected into RL training eliminate "
        "the reference model entirely — Jasmia uses environment-stored weight "
        "snapshots as a simulation baseline, cutting compute enough to train on "
        "a MacBook"
    ),
    candidate_tie_backs=[
        (
            "Kaplan et al.'s OpenAI scaling-laws paper (compute > data > "
            "parameters) — Jasmia's NeurIPS result directly contradicts its "
            "data-quality blindspot"
        ),
        (
            "Microsoft Project Bonsai's industrial RL work — Jasmia built RL "
            "robotic-arm agents for Shell and Pepsico there before moving to "
            "Collide"
        ),
        (
            "GRPO (Group Relative Policy Optimization) reward-hacking failure "
            "mode — the paper 'Beyond Static Snapshots' documents four "
            "structural failures in current agentic eval frameworks"
        ),
    ],
)


# ────────────────────────────────────────────────────────────────────────────
# card_length_compliance_score
# ────────────────────────────────────────────────────────────────────────────


def test_length_compliance_perfect_on_v4_prod() -> None:
    score, violations = card_length_compliance_score(V4_PROD)
    assert score == 1.0
    assert violations == []


def test_length_compliance_flags_overlong_fields() -> None:
    overlong = TopicCard(
        title="t",
        core_mechanism="word " * 30,  # 30 words → violation
        best_example="short example",
    )
    score, violations = card_length_compliance_score(overlong)
    assert score < 1.0
    assert any("core_mechanism" in v for v in violations)


def test_length_compliance_checks_tieback_items_individually() -> None:
    card = TopicCard(
        title="t",
        candidate_tie_backs=["short tie", "word " * 30],
    )
    score, violations = card_length_compliance_score(card)
    assert score < 1.0
    assert any("candidate_tie_backs" in v for v in violations)


# ────────────────────────────────────────────────────────────────────────────
# card_distinctness_score — the load-bearing metric
# ────────────────────────────────────────────────────────────────────────────


def test_distinctness_manual_beats_v5_auto() -> None:
    """The empirical anchor: manual card has genuinely distinct sub-topics,
    v5_auto collapses (core_mechanism and best_example both about GCE/RL)."""
    manual, _ = card_distinctness_score(MANUAL_ENRICHED)
    v5, _ = card_distinctness_score(V5_AUTO)
    assert manual > v5, f"manual={manual:.2f} should beat v5_auto={v5:.2f}"


def test_distinctness_collapses_to_zero_for_identical_fields() -> None:
    identical = TopicCard(
        title="t",
        core_mechanism="grounded continuous evaluation prevents reward hacking",
        best_example="grounded continuous evaluation prevents reward hacking",
        second_example="grounded continuous evaluation prevents reward hacking",
        transferable_pattern="grounded continuous evaluation prevents reward hacking",
        main_tension="grounded continuous evaluation prevents reward hacking",
    )
    score, violations = card_distinctness_score(identical)
    assert score < 0.2  # near-zero distinctness
    assert violations  # should flag overlapping pairs


def test_distinctness_perfect_for_unrelated_fields() -> None:
    """Hand-crafted card where every field is about a different domain."""
    diverse = TopicCard(
        title="t",
        core_mechanism="Monte Carlo simulations predict failing runs early",
        best_example="JSA safety reports require pushback on sycophantic outputs",
        second_example="NeurIPS paper argued scaling bad data degrades performance",
        main_tension="GRPO reward-hacks via keyword shortcuts not physics",
        transferable_pattern="MacBook training using deterministic environments",
    )
    score, _ = card_distinctness_score(diverse)
    assert score > 0.7


# ────────────────────────────────────────────────────────────────────────────
# card_specificity_score
# ────────────────────────────────────────────────────────────────────────────


def test_specificity_rewards_proper_nouns() -> None:
    """v4_prod has proper nouns (Shell, Pepsico, GCE, Monte Carlo) so it scores
    above a fully-abstract card."""
    abstract = TopicCard(
        title="generic article",
        core_mechanism="the system uses evaluation to prevent failure",
        best_example="a process trained models to avoid reward hacking",
        second_example="another approach scaled data quality",
        main_tension="trade-off between approaches",
        transferable_pattern="reusable evaluation technique",
    )
    abs_score, _ = card_specificity_score(abstract)
    v4_score, _ = card_specificity_score(V4_PROD)
    assert v4_score > abs_score


# ────────────────────────────────────────────────────────────────────────────
# card_tieback_concreteness_score
# ────────────────────────────────────────────────────────────────────────────


def test_tieback_concreteness_rejects_concept_labels() -> None:
    """v4_prod's tie-backs are concept labels ('RLHF', 'Data-centric AI');
    manual_enriched names papers + people. Manual must win."""
    v4_score, _ = card_tieback_concreteness_score(V4_PROD)
    manual_score, _ = card_tieback_concreteness_score(MANUAL_ENRICHED)
    assert manual_score > v4_score
    assert v4_score < 0.5  # mostly weak tie-backs


def test_tieback_concreteness_zero_for_pure_concept_labels() -> None:
    card = TopicCard(
        title="t",
        candidate_tie_backs=["RLHF", "chain-of-thought", "data-centric AI"],
    )
    score, violations = card_tieback_concreteness_score(card)
    assert score == 0.0
    assert len(violations) == 3


def test_tieback_concreteness_full_for_attributed_concretes() -> None:
    card = TopicCard(
        title="t",
        candidate_tie_backs=[
            "Kaplan et al.'s OpenAI scaling-laws paper",
            "Anthropic Constitutional AI critique of pure-RL alignment",
        ],
    )
    score, _ = card_tieback_concreteness_score(card)
    assert score == 1.0


def test_tieback_concreteness_handles_empty_tiebacks() -> None:
    card = TopicCard(title="t", candidate_tie_backs=None)
    score, violations = card_tieback_concreteness_score(card)
    assert score == 1.0  # vacuously perfect
    assert violations == []


# ────────────────────────────────────────────────────────────────────────────
# combined_card_quality_score — the empirical-anchor test
# ────────────────────────────────────────────────────────────────────────────


def test_combined_score_ranks_manual_above_both_auto_cards() -> None:
    """The single load-bearing assertion: MANUAL_ENRICHED must outscore both
    auto-extracted cards. If it does not, the metric has lost the signal we
    confirmed downstream.

    Empirical downstream proxy: sub-topic diversity in 21-turn replay.
    - MANUAL_ENRICHED: 6/6 sub-topics surfaced
    - V4_PROD:        4/6 sub-topics surfaced
    - V5_AUTO:        4/6 sub-topics surfaced (lock-rate slightly higher than v4)

    Downstream signal between V4_PROD and V5_AUTO is itself noisy (sub-topic
    diversity ties), so the metric is not required to rank them — only to put
    MANUAL clearly above both.
    """
    manual = combined_card_quality_score(MANUAL_ENRICHED)
    v4 = combined_card_quality_score(V4_PROD)
    v5 = combined_card_quality_score(V5_AUTO)
    assert (
        manual.total > v4.total
    ), f"manual={manual.total:.3f} should beat v4_prod={v4.total:.3f}"
    assert (
        manual.total > v5.total
    ), f"manual={manual.total:.3f} should beat v5_auto={v5.total:.3f}"


def test_combined_score_returns_subscores() -> None:
    """The combined score must expose its four sub-scores so a failing card
    is diagnosable (which dimension dragged it down)."""
    result = combined_card_quality_score(V4_PROD)
    assert 0.0 <= result.length_compliance <= 1.0
    assert 0.0 <= result.distinctness <= 1.0
    assert 0.0 <= result.specificity <= 1.0
    assert 0.0 <= result.tieback_concreteness <= 1.0
    assert 0.0 <= result.total <= 1.0


# ────────────────────────────────────────────────────────────────────────────
# score_hook_lengths (Phase 2 / Cycle 2.1)
# ────────────────────────────────────────────────────────────────────────────


def test_score_hook_lengths_pass_threshold() -> None:
    result = score_hook_lengths({"core_mechanism": "compact direct hook"})
    assert len(result) == 1
    assert result[0].attribute == "core_mechanism"
    assert result[0].word_count == 3
    assert result[0].passes_threshold


def test_score_hook_lengths_empty_counts_as_fail() -> None:
    result = score_hook_lengths({"core_mechanism": ""})
    assert len(result) == 1
    assert result[0].word_count == 0
    assert not result[0].passes_threshold


def test_score_hook_lengths_long_fails() -> None:
    long = (
        "AI companies must invest heavily in proprietary IP because the market "
        "sustains only a handful"
    )
    result = score_hook_lengths({"core_mechanism": long})
    assert result[0].word_count == 15
    assert not result[0].passes_threshold


def test_score_hook_lengths_strips_markdown_bullets() -> None:
    result = score_hook_lengths({"core_mechanism": "- winner take most market"})
    assert result[0].word_count == 4
    assert result[0].passes_threshold


def test_score_hook_lengths_tieback_list_per_entry() -> None:
    result = score_hook_lengths(
        {"candidate_tie_backs": ["short one", "another quick tie"]}
    )
    assert len(result) == 2
    assert result[0].attribute == "candidate_tie_backs[0]"
    assert result[0].word_count == 2
    assert result[1].attribute == "candidate_tie_backs[1]"
    assert result[1].word_count == 3


def test_score_hook_lengths_skips_attributes_not_in_card() -> None:
    """Missing-key attributes are skipped (not failed) so callers can score partial cards."""
    result = score_hook_lengths({"core_mechanism": "hook"})
    assert [r.attribute for r in result] == ["core_mechanism"]


def test_score_hook_lengths_custom_threshold() -> None:
    """Threshold is configurable; threshold=3 fails a 4-word hook."""
    result = score_hook_lengths({"core_mechanism": "four word hook here"}, threshold=3)
    assert result[0].word_count == 4
    assert not result[0].passes_threshold
    assert result[0].threshold == 3


# ────────────────────────────────────────────────────────────────────────────
# extract_topic_card_dict + aggregate_hook_lengths (Phase 2 / Cycle 2.2)
# ────────────────────────────────────────────────────────────────────────────


def test_extract_topic_card_dict_parses_fenced_json() -> None:
    text = (
        "Core idea: ...\n\n"
        "## Topic Card\n```json\n"
        '{"core_mechanism": "hook", "candidate_tie_backs": ["a", "b"]}\n'
        "```\n"
    )
    card = extract_topic_card_dict(text)
    assert card == {"core_mechanism": "hook", "candidate_tie_backs": ["a", "b"]}


def test_extract_topic_card_dict_returns_none_when_missing() -> None:
    assert extract_topic_card_dict("no card here") is None


def test_extract_topic_card_dict_returns_none_on_malformed_json() -> None:
    text = "## Topic Card\n```json\n{broken\n```\n"
    assert extract_topic_card_dict(text) is None


def test_aggregate_hook_lengths_median_and_pass_rate() -> None:
    """Two cards: one all-short hook, one all-long. Median + pass rate per attribute."""
    cards = [
        {"core_mechanism": "short hook one"},  # 3 words → pass
        {
            "core_mechanism": "this is a much longer hook than the threshold allows"
        },  # 10 → fail
    ]
    agg = aggregate_hook_lengths(cards, threshold=8)
    assert agg["core_mechanism"].median_word_count == 6.5
    assert agg["core_mechanism"].pass_rate == 0.5
    assert agg["core_mechanism"].n == 2


def test_aggregate_hook_lengths_skips_attributes_absent_from_all_cards() -> None:
    agg = aggregate_hook_lengths([{"core_mechanism": "hook"}], threshold=8)
    assert "core_mechanism" in agg
    assert "transferable_pattern" not in agg  # never appeared
