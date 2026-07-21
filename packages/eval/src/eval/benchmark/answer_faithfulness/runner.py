import argparse
import asyncio
import json
import statistics

from pathlib import Path

from agent.tools.grounding import build_citable_units

from eval.benchmark.answer_faithfulness import arms, load_cases, load_gold, scorers
from eval.benchmark.answer_faithfulness.schema import NarrativeVerdict, acceptable

# Transient per-run arm dumps (gitignored) — NOT committed fixtures. The jury
# reads these to build labeling packets; they are run artifacts, not gold.
OUT_DIR = Path(__file__).parent / "runs"


async def run_and_score_deterministic(arm: str) -> list[dict]:
    gold = {g.iid: g for g in load_gold()}
    cases = load_cases()
    rows = []
    for iid, g in gold.items():
        case = cases[iid]
        out = await arms.run_arm(arm, case)
        units = build_citable_units(case.content_md)
        leak = scorers.cite_leak(out.rendered_answer)
        hyg = scorers.hygiene(out, units)
        idx = scorers.index_correctness(out, g, units)
        rows.append(
            {
                "iid": iid,
                "arm": arm,
                "rendered_answer": out.rendered_answer,
                "claims": [c.model_dump() for c in out.claims],
                "cite_leak": leak,
                "dangling": hyg["dangling_count"],
                "uncited": hyg["uncited_count"],
                "coverage": hyg["coverage"],
                "index_correct_rate": idx["index_correct_rate"],
                "unscoreable_claims": idx["unscoreable_claims"],
            }
        )
    OUT_DIR.mkdir(exist_ok=True)
    with open(OUT_DIR / f"arm_outputs_{arm}.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return rows


def merge_verdicts(det_rows: list[dict], jury_verdicts: list[dict]) -> list[dict]:
    from eval.benchmark.answer_faithfulness.jury import verdict_must_recall

    jury_by_key = {(j["iid"], j["arm"]): j for j in jury_verdicts}
    merged = []
    for det in det_rows:
        key = (det["iid"], det["arm"])
        j = jury_by_key.get(key)
        if j is None:
            # Fail LOUD: a scored det row with no jury verdict would otherwise
            # silently auto-fail (must_recall=0) while the other axes take their
            # permissive defaults — biasing one arm of a paired A/B with no signal
            # that jury data was incomplete. Score every arm's items or none.
            raise KeyError(
                f"no jury verdict for (iid={key[0]}, arm={key[1]}); "
                "the jury pass is incomplete for this arm"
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


def mcnemar_discordance(
    c_accept: list[bool], flip_accept: list[bool]
) -> tuple[int, int]:
    b = sum(1 for c, f in zip(c_accept, flip_accept) if c and not f)
    c = sum(1 for c_, f in zip(c_accept, flip_accept) if f and not c_)
    return b, c


def report(arm_rows: dict[str, list[dict]]) -> dict:
    out: dict = {}
    for arm, rows in arm_rows.items():
        n = len(rows)
        out[arm] = {
            "n": n,
            "acceptable_rate": (
                sum(1 for r in rows if r.get("acceptable")) / n if n else 0.0
            ),
            "leak_rate": sum(1 for r in rows if r.get("leak")) / n if n else 0.0,
            "cite_leak_rate": sum(1 for r in rows if r.get("cite_leak")) / n
            if n
            else 0.0,
            "mean_must_recall": (
                statistics.fmean(r.get("must_recall", 0.0) for r in rows) if n else 0.0
            ),
            "mean_index_correct_rate": (
                statistics.fmean(r.get("index_correct_rate", 0.0) for r in rows)
                if n
                else 0.0
            ),
            "unscoreable_count": sum(r.get("unscoreable_claims", 0) for r in rows),
        }
    if "C" in arm_rows and "claims_first" in arm_rows:
        c_by_iid = {r["iid"]: r.get("acceptable", False) for r in arm_rows["C"]}
        f_by_iid = {
            r["iid"]: r.get("acceptable", False) for r in arm_rows["claims_first"]
        }
        common = sorted(set(c_by_iid) & set(f_by_iid))
        b, c = mcnemar_discordance(
            [c_by_iid[i] for i in common], [f_by_iid[i] for i in common]
        )
        out["mcnemar_C_vs_claims_first"] = {"b": b, "c": c}
    return out


def _print_report(rep: dict) -> None:
    for arm, stats in rep.items():
        if arm.startswith("mcnemar"):
            print(f"{arm}: b={stats['b']} c={stats['c']}")
            continue
        print(
            f"{arm}: n={stats['n']} acceptable_rate={stats['acceptable_rate']:.2f} "
            f"leak_rate={stats['leak_rate']:.2f} mean_must_recall={stats['mean_must_recall']:.2f} "
            f"mean_index_correct_rate={stats['mean_index_correct_rate']:.2f} "
            f"unscoreable={stats['unscoreable_count']}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--arms", default="C,claims_first")
    args = parser.parse_args()
    arm_names = [a.strip() for a in args.arms.split(",") if a.strip()]

    async def _run_all() -> dict[str, list[dict]]:
        return {arm: await run_and_score_deterministic(arm) for arm in arm_names}

    arm_rows = asyncio.run(_run_all())
    # narrative axis (must_recall/on_question/etc.) isn't merged yet — this
    # deterministic-only report just shows cite_leak/hygiene/index_correct_rate.
    det_only_report = {
        arm: [
            {**r, "leak": r["cite_leak"], "acceptable": not r["cite_leak"]}
            for r in rows
        ]
        for arm, rows in arm_rows.items()
    }
    _print_report(report(det_only_report))
