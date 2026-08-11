# tests/eval/test_score_registry.py
"""Registry guards.

`test_registry_matches_posted_scores` tripwires *accidental* edits to the
registry: it holds an independent hand-maintained copy of the expected names,
so changing `registry.py` without updating this copy fails the test (forcing a
deliberate edit on both). It does NOT by itself prove `run.py` posts these
names — `test_run_answer_scores_declared` closes that gap for the run.py-
composed answer scores, and `run.py:post_scores_to_langfuse` warns at post time
on any name it emits that the registry does not declare.
"""

from eval.session_scores.registry import SCORE_CONFIGS, SCORE_NAMES

# Independent copy of the names the registry should declare — must be edited by
# hand alongside registry.py (that lockstep is the whole point of this tripwire).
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
        "answer_fabrication_free",
        "answer_judged_coverage",
        "answer_structural_integrity",
        "spoken_faithful",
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


def test_run_answer_scores_declared():
    # Real coupling check: the answer_* scores are composed in run.py (not near
    # the registry), so they are the likeliest to drift. Assert every key run.py
    # actually emits for them is declared in the registry.
    from agent.evaluators.run import _aggregate_answer_scores

    stat = {"coverage": 0.0, "uncited_count": 0, "dangling_count": 0, "claim_count": 1}
    posted = _aggregate_answer_scores([stat])
    assert set(posted) <= SCORE_NAMES
