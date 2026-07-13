"""Live gate for the ask_about_content grounding verifier.

Runs the REAL verifier flow (build_citable_units → real sub-agent call_structured
→ verify_grounding → render_verified_reply) against real content, and asserts the
rendered outcome per-item against the hand-labelled golden set. This is the release
gate: `ASK_ABOUT_CONTENT_VERIFY` must not be enabled live until this is green.

The gate is a PER-ITEM assert (outcome == expect), not a rate threshold. A missing
content_id is a hard error (gate mode) — a release gate must not go green on a
partial corpus.

Run:
    uv run poe test-verifier

Requires: EVAL_MODEL + EVAL_API_KEY (.env.eval) + a corpus.db carrying the fixture
content_ids (set VERIFIER_CORPUS_DB to a prod snapshot; defaults to data/corpus.db).
"""

import os

from pathlib import Path

import pytest

# Skip module entirely if eval config is missing — avoids collecting the live
# gate as skipped tests on plain `uv run poe test`.
if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
    pytest.skip(
        "EVAL_MODEL or EVAL_API_KEY not set (configure in .env.eval)",
        allow_module_level=True,
    )

from eval.benchmark.verifier.runner import (  # noqa: E402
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
    / "benchmark"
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item", _ITEMS, ids=[f"{i.split}:{i.content_id[:24]}" for i in _ITEMS]
)
async def test_verifier_item(item):
    # run_one raises on an absent content_id → hard fail (gate mode, no silent skip).
    # matched_expectation folds in spoken_valid, so a grounded class with an empty
    # rendered_answer (a broken spoken reply) fails even though the bucket is right.
    score = await run_one(item, _CORPUS_DB)
    assert score.matched_expectation, (
        f"{item.split} item expected {item.expect}, got {score.outcome} "
        f"(spoken_valid={score.spoken_valid}) for "
        f"{item.content_id!r} / {item.question!r}"
    )
