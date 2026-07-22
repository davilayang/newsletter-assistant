"""Offline baseline harness for the ask_about_content grounding verifier's lexical check.

Runs the REAL lexical verifier flow (build_citable_units → real sub-agent call_structured
→ verify_grounding → render_verified_reply) against real content, and REPORTS the
outcome per-item against the hand-labelled golden set. `ask_about_content` is
observe-only now (Cluster B refactor) — nothing live gates on this anymore. These
measurements exist so a future semantic verifier can be raced against this lexical
baseline (user decision 2026-07-20) — see
packages/eval/src/eval/grader_validation/verifier/README.md.

Run:
    uv run poe test-verifier

Requires: EVAL_MODEL + EVAL_API_KEY (.env.eval) + a corpus.db carrying the fixture
content_ids (set VERIFIER_CORPUS_DB to a prod snapshot; defaults to data/corpus.db).
"""

import os
import warnings

from pathlib import Path

import pytest

# Skip module entirely if eval config is missing — avoids collecting the baseline
# harness as skipped tests on plain `uv run poe test`.
if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
    pytest.skip(
        "EVAL_MODEL or EVAL_API_KEY not set (configure in .env.eval)",
        allow_module_level=True,
    )

from eval.grader_validation.verifier.runner import (  # noqa: E402
    aggregate,
    load_verifier_golden,
    run_one,
)

pytestmark = [pytest.mark.verifier]

_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "packages"
    / "eval"
    / "src"
    / "eval"
    / "grader_validation"
    / "verifier"
    / "fixtures"
    / "verifier_golden.yaml"
)
_CORPUS_DB = Path(
    os.getenv(
        "VERIFIER_CORPUS_DB",
        str(Path(__file__).resolve().parents[2] / "data" / "corpus.db"),
    )
)
_ITEMS = load_verifier_golden(_FIXTURE)
_scores = []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item", _ITEMS, ids=[f"{i.split}:{i.content_id[:24]}" for i in _ITEMS]
)
async def test_verifier_item(item):
    # run_one raises on an absent content_id — a harness setup problem (fixture
    # content missing from the corpus), not a quality signal, so it still hard-fails.
    score = await run_one(item, _CORPUS_DB)
    _scores.append(score)
    if not score.matched_expectation:
        # Report-only: no live component gates on the lexical baseline anymore.
        warnings.warn(
            f"{item.split} item expected {item.expect}, got {score.outcome} "
            f"(spoken_valid={score.spoken_valid}) for "
            f"{item.content_id!r} / {item.question!r}"
        )


def test_verifier_baseline_report():
    # Smoke check that the baseline harness ran and produced its metric keys —
    # NOT a quality threshold. There is nothing live left to gate.
    assert _scores, "no verifier items scored — did test_verifier_item run first?"
    report = aggregate(_scores)
    assert report.over_refusal_rate is not None
    assert report.refusal_miss_rate is not None
    print(
        f"[verifier baseline] over_refusal_rate={report.over_refusal_rate:.3f} "
        f"refusal_miss_rate={report.refusal_miss_rate:.3f} n={len(_scores)}"
    )
