"""Regression floor for the shipped ask_about_content answer shape.

Runs the REAL shipped answer path (compose_answer_instruction -> call_structured
-> ContentAnswer, claims-first) over the committed 31-item gold and asserts the
DETERMINISTIC axes (cite-leak, index-correctness) have not regressed past
tolerance vs baseline.json. The full `acceptable` gate needs the hand-run
cross-family jury merged in (see packages/eval/src/eval/merge_gates/answer_faithfulness/README.md)
— that stays a documented manual pass, not a headless assertion.

Run:
    uv run poe test-answer-faithfulness

Requires: EVAL_MODEL + EVAL_API_KEY (.env.eval). The gold carries content inline
(fixtures/cases.jsonl) — no corpus.db needed.
"""

import json
import os

from pathlib import Path

import pytest

# Skip module entirely if eval config is missing — avoids collecting the harness
# as skipped tests on plain `uv run poe test`.
if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
    pytest.skip(
        "EVAL_MODEL or EVAL_API_KEY not set (configure in .env.eval)",
        allow_module_level=True,
    )

from eval.merge_gates.answer_faithfulness import (  # noqa: E402
    check_regression,
    report,
    run_and_score_deterministic,
)

pytestmark = [pytest.mark.answer_faithfulness_eval]

_BASELINE = (
    Path(__file__).resolve().parents[2]
    / "packages"
    / "eval"
    / "src"
    / "eval"
    / "merge_gates"
    / "answer_faithfulness"
    / "baseline.json"
)


@pytest.mark.asyncio
async def test_deterministic_axes_have_not_regressed():
    if not _BASELINE.exists():
        pytest.skip(
            "baseline.json not recorded yet — run `uv run python -m "
            "eval.merge_gates.answer_faithfulness.runner` once against the shipped "
            "shape and commit the deterministic axes (cite_leak_rate, "
            "mean_index_correct_rate) as the floor."
        )
    baseline = json.loads(_BASELINE.read_text())
    rows = await run_and_score_deterministic()
    # Deterministic-only view: leak == cite_leak (no jury merged in this headless
    # pass). check_regression only inspects the axes present in baseline.json, so
    # the jury-dependent `acceptable` floor is never asserted here.
    det = [{**r, "leak": r["cite_leak"]} for r in rows]
    rep = report(det)
    regressed = check_regression(rep, baseline)
    assert not regressed, (
        f"deterministic axes regressed vs baseline.json: {regressed} "
        f"(current cite_leak_rate={rep['cite_leak_rate']:.3f}, "
        f"mean_index_correct_rate={rep['mean_index_correct_rate']:.3f})"
    )
