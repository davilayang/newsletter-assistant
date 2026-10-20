import argparse
import asyncio
import json
import statistics

from datetime import date
from pathlib import Path

from core.grounding import (
    ContentAnswer,
    build_citable_units,
    compose_answer_instruction,
)
from core.grounding_format import format_numbered_source
from core.llm import call_structured

from eval.merge_gates.answer_faithfulness import load_cases, load_gold, scorers
from eval.merge_gates.answer_faithfulness.schema import (
    Case,
    ItemOutput,
    NarrativeVerdict,
    acceptable,
)

# Transient per-run dump (gitignored) — NOT a committed fixture. The jury reads
# this to build labeling packets; it is a run artifact, not gold.
OUT_DIR = Path(__file__).parent / "runs"

# Which direction is "worse" per axis, for check_regression. Everything not
# listed is higher-is-better (acceptable_rate, mean_index_correct_rate, ...).
_LOWER_IS_BETTER = {"cite_leak_rate", "leak_rate", "unscoreable_count"}

# Axes noisy enough that the default tolerance would fire on run-to-run variance.
# mean_citation_precision measured a 0.06 standard error of the mean across the 31
# items, so 0.15 is ~2.5 SE — still far inside the 0.40 gap between a real run
# (0.51) and the same run with every statement citing every unit (0.11).
_AXIS_TOLERANCE = {"mean_citation_precision": 0.15}


def _numbered_units(case: Case) -> tuple[list[str], str]:
    units = build_citable_units(case.content_md)
    return units, format_numbered_source(units)


async def run_shipped(case: Case) -> ItemOutput:
    # The single scored subject: the shipped ask_about_content answer path, called
    # through the SAME seam prod and the verifier eval use (compose_answer_instruction
    # + the production ContentAnswer schema) so the eval measures exactly what ships.
    # No prompt fork, no arm registry — the answer-shape decision race is over.
    _, numbered = _numbered_units(case)
    answer, _ = await call_structured(
        content=numbered,
        instruction=compose_answer_instruction(case.question),
        schema=ContentAnswer,
        caller_name="answer_faithfulness",
    )
    return ItemOutput(
        iid=case.row,
        rendered_answer=answer.rendered_answer,
        statements=answer.statements,
    )


async def run_and_score_deterministic() -> list[dict]:
    gold = {g.iid: g for g in load_gold()}
    cases = load_cases()
    rows = []
    for iid, g in gold.items():
        case = cases[iid]
        out = await run_shipped(case)
        units = build_citable_units(case.content_md)
        leak = scorers.cite_leak(out.rendered_answer)
        hyg = scorers.hygiene(out, units)
        idx = scorers.index_correctness(out, g, units)
        rows.append(
            {
                "iid": iid,
                "rendered_answer": out.rendered_answer,
                "statements": [c.model_dump() for c in out.statements],
                "cite_leak": leak,
                "dangling": hyg["dangling_count"],
                "uncited": hyg["uncited_count"],
                "coverage": hyg["coverage"],
                "index_correct_rate": idx["index_correct_rate"],
                "scoreable_statements": idx["scoreable_statements"],
                "citation_precision": scorers.citation_precision(out, units),
                "unscoreable_statements": idx["unscoreable_statements"],
            }
        )
    OUT_DIR.mkdir(exist_ok=True)
    with open(OUT_DIR / "outputs.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return rows


def merge_verdicts(det_rows: list[dict], jury_verdicts: list[dict]) -> list[dict]:
    from eval.merge_gates.answer_faithfulness.jury import verdict_must_recall

    jury_by_iid = {j["iid"]: j for j in jury_verdicts}
    merged = []
    for det in det_rows:
        j = jury_by_iid.get(det["iid"])
        if j is None:
            # Fail LOUD: a scored det row with no jury verdict would otherwise
            # silently auto-fail (must_recall=0) while the other axes take their
            # permissive defaults — a regression with no signal that jury data was
            # incomplete. Score every item or none.
            raise KeyError(
                f"no jury verdict for iid={det['iid']}; the jury pass is incomplete"
            )
        leak = bool(det.get("cite_leak", False)) or bool(j["leak"])
        # per-fact must_recall when the jury emitted facts_present; else the
        # legacy float (verdict_must_recall normalises both, raises if neither).
        verdict = NarrativeVerdict(
            leak=leak,
            must_recall=verdict_must_recall(j),
            flags_boundary=bool(j["flags_boundary"]),
            over_refuse=bool(j["over_refuse"]),
            on_question=bool(j["on_question"]),
        )
        merged.append(
            {
                **det,
                "leak": leak,
                "must_recall": verdict.must_recall,
                "flags_boundary": verdict.flags_boundary,
                "over_refuse": verdict.over_refuse,
                "on_question": verdict.on_question,
                "acceptable": acceptable(verdict),
            }
        )
    return merged


def report(rows: list[dict]) -> dict:
    n = len(rows)
    # Unanswerable gold items carry no must_cover facts, so their 0.0 recall means
    # "nothing to score", not "got everything wrong" — averaging them in dragged the
    # committed floor down ~4 points.
    recall_rates = [
        r.get("index_correct_rate", 0.0)
        for r in rows
        if r.get("scoreable_statements", 0)
    ]
    return {
        "n": n,
        "acceptable_rate": (
            sum(1 for r in rows if r.get("acceptable")) / n if n else 0.0
        ),
        "leak_rate": sum(1 for r in rows if r.get("leak")) / n if n else 0.0,
        "cite_leak_rate": (
            sum(1 for r in rows if r.get("cite_leak")) / n if n else 0.0
        ),
        "mean_must_recall": (
            statistics.fmean(r.get("must_recall", 0.0) for r in rows) if n else 0.0
        ),
        "mean_index_correct_rate": (
            statistics.fmean(recall_rates) if recall_rates else 0.0
        ),
        "mean_citation_precision": (
            statistics.fmean(r.get("citation_precision", 0.0) for r in rows)
            if n
            else 0.0
        ),
        "unscoreable_count": sum(r.get("unscoreable_statements", 0) for r in rows),
    }


def check_regression(rep: dict, baseline: dict, tol: float = 0.05) -> list[str]:
    # Which axes dropped more than `tol` below the committed baseline. Higher-is-
    # better axes regress when they fall; the _LOWER_IS_BETTER axes regress when
    # they rise. Only numeric axes present in BOTH are compared — the shim passes
    # a baseline holding only the deterministic axes (cite_leak / index-correct),
    # so the jury-dependent acceptable floor stays a documented manual pass.
    regressed = []
    for axis, base_val in baseline.items():
        if axis not in rep or not isinstance(base_val, (int, float)):
            continue
        cur = rep[axis]
        axis_tol = _AXIS_TOLERANCE.get(axis, tol)
        if axis in _LOWER_IS_BETTER:
            if cur > base_val + axis_tol:
                regressed.append(axis)
        elif cur < base_val - axis_tol:
            regressed.append(axis)
    return regressed


def record_baseline(rep: dict, path: Path) -> dict:
    # The committed regression floor the shim asserts against: only the
    # deterministic axes (the jury-scored `acceptable` floor is a manual pass, so
    # it is deliberately NOT frozen here). Reproducible from a runner pass, never
    # hand-typed.
    baseline = {
        "cite_leak_rate": rep["cite_leak_rate"],
        "mean_index_correct_rate": rep["mean_index_correct_rate"],
        "mean_citation_precision": rep["mean_citation_precision"],
        "n": rep["n"],
        "recorded": date.today().isoformat(),
    }
    path.write_text(json.dumps(baseline, indent=2) + "\n")
    return baseline


def _print_report(rep: dict) -> None:
    print(
        f"n={rep['n']} acceptable_rate={rep['acceptable_rate']:.2f} "
        f"leak_rate={rep['leak_rate']:.2f} cite_leak_rate={rep['cite_leak_rate']:.2f} "
        f"mean_must_recall={rep['mean_must_recall']:.2f} "
        f"mean_index_correct_rate={rep['mean_index_correct_rate']:.2f} "
        f"mean_citation_precision={rep['mean_citation_precision']:.2f} "
        f"unscoreable={rep['unscoreable_count']}"
    )


if __name__ == "__main__":
    # Dumps per-item outputs + labeling packets for the hand-run jury pass — the
    # one thing the headless shim can't do. Deterministic axes are gated by the
    # pytest shim (test_answer_faithfulness_eval.py) against baseline.json;
    # --record-baseline (re)writes that committed floor from this run.
    from eval.merge_gates.answer_faithfulness.jury import build_labeling_packet

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--record-baseline",
        action="store_true",
        help=(
            "write the deterministic axes of this run to baseline.json (the committed "
            "floor)"
        ),
    )
    args = parser.parse_args()

    rows = asyncio.run(run_and_score_deterministic())
    gold = {g.iid: g for g in load_gold()}
    cases = load_cases()

    with open(OUT_DIR / "packets.jsonl", "w") as f:
        for r in rows:
            out = ItemOutput(iid=r["iid"], rendered_answer=r["rendered_answer"])
            packet = build_labeling_packet(gold[r["iid"]], cases[r["iid"]], out)
            f.write(json.dumps({"iid": r["iid"], "packet": packet}) + "\n")

    # deterministic-only view (cite_leak/hygiene/index_correct) — the acceptable
    # gate needs the jury merged in via merge_verdicts.
    det_only = [
        {**r, "leak": r["cite_leak"], "acceptable": not r["cite_leak"]} for r in rows
    ]
    rep = report(det_only)
    _print_report(rep)
    if args.record_baseline:
        baseline_path = Path(__file__).parent / "baseline.json"
        record_baseline(rep, baseline_path)
        print(f"[recorded baseline] {baseline_path}")
