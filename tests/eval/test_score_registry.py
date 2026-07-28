# tests/eval/test_score_registry.py
"""Guards the single-source score registry against silent drift."""

from eval.session_scores.registry import SCORE_CONFIGS, SCORE_NAMES

# The scores run.py posts today. Locked so any registry add/rename/remove is a
# deliberate edit here, not an accident — the drift the old yaml could not catch.
EXPECTED_NAMES = frozenset(
    {
        "content_retrieval_success",
        "context_pressure",
        "write_gate",
        "prompt_injection",
        "untrusted_content_tagging",
        "knowledge_save_success",
        "pii_safe",
        "answer_coverage",
        "answer_uncited_rate",
        "answer_dangling_rate",
        "answer_claim_count",
    }
)


def test_registry_matches_posted_scores():
    assert SCORE_NAMES == EXPECTED_NAMES


def test_names_unique():
    names = [c.name for c in SCORE_CONFIGS]
    assert len(names) == len(set(names))


def test_routes_valid():
    for c in SCORE_CONFIGS:
        assert c.route in {"online_trend", "online_gate", "observe"}, c.name


def test_ranges_ordered():
    for c in SCORE_CONFIGS:
        if c.min_value is not None and c.max_value is not None:
            assert c.min_value < c.max_value, c.name
