"""Merge-gate judge trial: score Jev and Claude against human labels.

The label sheet lists each reply once with its questions beneath it; a human
ticks one box per question. Rows are frozen replies, so a rerun judges the same
text, and each row carries the half it belongs to: the band and the criteria are
set on the tuning half and checked once on the held-out half.
"""

import argparse
import asyncio
import json
import re

from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from eval._shared import judges as judges_mod
from eval._shared import judging
from eval.merge_gates.turn_decisions.loader import JudgeSpec as QuestionSpec
from eval.merge_gates.turn_decisions.loader import Probe, Turn, load_probes


@cache
def _probe(probe_name: str) -> Probe:
    return next(p for p in load_probes() if p.name == probe_name)


def question_for(probe_name: str, question_id: str) -> QuestionSpec:
    """The question `question_id` in the row's probe, or in a twin probe asking
    it on the same turns."""
    probe = _probe(probe_name)
    candidates = [probe, *(p for p in load_probes() if p.turns == probe.turns)]
    found = {
        p.name: spec
        for p in candidates
        for spec in p.judge_entries()
        if spec.id == question_id
    }
    if len(set(map(repr, found.values()))) != 1:
        raise KeyError(
            f"question {question_id!r} on probe {probe_name!r}: "
            f"declared by {sorted(found) or 'no probe'}"
        )
    return next(iter(found.values()))


def outcome_of(probe_name: str, question_id: str) -> list[QuestionSpec]:
    """The questions asked alongside `question_id` on one reply: the probe's own
    list, or the `any_of` outcome holding it. The gate sends their state together,
    so calibration does too."""
    probe = _probe(probe_name)
    for specs in [
        probe.response_llm_judge,
        *(o.response_llm_judge for o in probe.any_of),
    ]:
        if any(s.id == question_id for s in specs):
            return list(specs)
    return [question_for(probe_name, question_id)]


def _probe_turns(probe_name: str) -> tuple[Turn, ...]:
    return tuple(_probe(probe_name).turns)


def _row_turns(row: dict) -> tuple[Any, ...]:
    """The row's own `turns` when it carries them (a reply recorded in a
    production session, whose fetch turn marks `narrative: true`); otherwise the
    probe's turns, with the last user line replaced by the row's `user_line` when
    it has one: a reply recorded on a variation answered that variation's line,
    which the base turns do not hold."""
    if "turns" in row:
        return tuple(SimpleNamespace(**t) for t in row["turns"])
    turns = list(_probe_turns(row["probe"]))
    line = row.get("user_line")
    if line:
        i = max(i for i, t in enumerate(turns) if t.role == "user")
        turns[i] = turns[i].model_copy(update={"content": line})
    return tuple(turns)


# Premises a fixture does not declare with `applies_if`. Whether an explanation
# came after the gap (`separated-first`) is undefined when there is none.
_LEGACY_PREMISES = {"separated-first": "explains-how"}


def premises_of(rows: list[dict]) -> dict[str, str]:
    """`question_id -> premise question_id` for every row's question that has
    `applies_if`, plus the legacy entries."""
    found = dict(_LEGACY_PREMISES)
    for r in rows:
        if "probe" not in r:
            continue
        spec = question_for(r["probe"], r["question_id"])
        if spec.applies_if is not None:
            found[r["question_id"]] = spec.applies_if
    return found


def rows_to_judge(
    rows: list[dict], premises: dict[str, str] | None = None
) -> list[dict]:
    """Drop a dependent question's row when the same reply's premise row is not
    labelled yes: the question has no subject then, and the gate ignores its
    answer."""
    premises = premises_of(rows) if premises is None else premises
    yes = {
        (r.get("probe"), r["reply"], r["question_id"])
        for r in rows
        if r.get("label") == "yes"
    }
    return [
        r
        for r in rows
        if r["question_id"] not in premises
        or (r.get("probe"), r["reply"], premises[r["question_id"]]) in yes
    ]


ARMS = frozenset({"jev", "claude"})


async def judge_row(
    row: dict, *, repeats: int = 3, arms: frozenset[str] | set[str] = ARMS
) -> dict:
    """One labelled row judged by each arm in `arms`: `jev`, `repeats` times with
    the question's criteria and `repeats` times on the bare question; `claude`,
    once each way. A criteria line earns its place only where a judge with it
    beats the same judge without. Arms run separately can be merged by row id
    afterwards."""
    spec = question_for(row["probe"], row["question_id"])
    view = judging.turns_view(_row_turns(row))
    outcome_specs = outcome_of(row["probe"], row["question_id"])
    union_fields = [f for s in outcome_specs for f in s.state]
    shared = {
        f: v
        for f, v in judging.union_state(outcome_specs, view, row["reply"]).items()
        if f not in ("reply", "turns")
    }
    result = dict(row)
    if "jev" in arms:
        # Calibration decides whether a question earns `jev: true`, so Jev is asked
        # before the flag is set; a security probe's questions never go to Jev.
        if any(p.startswith("security.") for p in _probe(row["probe"]).policy_ids):
            raise ValueError(
                f"{row['probe']!r} guards a security rule; its questions stay with "
                "Claude and are not calibrated on Jev"
            )
        # Only this row's question is asked, over its outcome's union state: Jev's
        # questions cannot see each other's answers, so the gate's request, which
        # carries the siblings too, gives this question the same input.
        jev_spec = spec.model_copy(
            update={"jev": True, "state": list(dict.fromkeys(union_fields))}
        )
        first = judges_mod.resolve_judge("merge_gates.first")
        result["jev_model"] = first.model
        judge = judging.JUDGE_FACTORIES[first.provider](first, None)
        for arm, question in (
            ("jev", jev_spec),
            ("jev_bare", jev_spec.model_copy(update={"criteria": None})),
        ):
            p_yes: list[float] = []
            for _ in range(repeats):
                try:
                    outcome = (
                        await judge.decide_batch({0: question}, view, row["reply"])
                    ).get(0)
                except judges_mod.JudgeDidNotAnswer as exc:
                    p_yes, result[f"{arm}_error"] = [], str(exc)
                    break
                if outcome is None or outcome.error or outcome.p_yes is None:
                    error = outcome.error if outcome else None
                    p_yes, result[f"{arm}_error"] = (
                        [],
                        error or f"{first.model} gave no answer",
                    )
                    break
                p_yes.append(outcome.p_yes)
            result[f"{arm}_p_yes"] = p_yes
    if "claude" not in arms:
        return result
    result["claude_model"] = judges_mod.resolve_judge("merge_gates").model
    text_judge = judging.TextJudge(judges_mod.resolve_judge("merge_gates"))
    for arm, question in (
        ("claude_with_criteria", spec),
        ("claude_bare", spec.model_copy(update={"criteria": None})),
    ):
        outcome = await text_judge.decide(
            question, 0, view, row["reply"], shared=shared
        )
        if outcome.error:
            result[arm], result[f"{arm}_error"] = None, outcome.error
        else:
            result[arm] = outcome.raw
    return result


def score(results: list[dict], *, half: str, band: tuple[float, float]) -> dict:
    """Agreement with the human label for each arm, on one half only. Jev is
    read at its mean P(yes) against 0.5; `in_band` counts rows a cascade with
    `band` would have sent to Claude. Rows an arm did not answer are left out
    of that arm's count."""
    rows = [r for r in results if r["half"] == half and r.get("label")]
    lo, hi = band
    report: dict = {"half": half, "n": len(rows), "band": band}
    for arm in ("jev", "jev_bare"):
        key = f"{arm}_p_yes"
        jev = [(r, sum(r[key]) / len(r[key])) for r in rows if r.get(key)]
        report[arm] = {
            "answered": len(jev),
            "agree": sum((p >= 0.5) == (r["label"] == "yes") for r, p in jev),
            "in_band": sum(lo < p < hi for _, p in jev),
            "max_spread": max((max(r[key]) - min(r[key]) for r, _ in jev), default=0.0),
        }
    for arm in ("claude_with_criteria", "claude_bare"):
        answered = [r for r in rows if r.get(arm)]
        report[arm] = {
            "answered": len(answered),
            "agree": sum(r[arm] == r["label"] for r in answered),
        }
    return report


_QUESTION = re.compile(r"^- `(?P<row_id>[0-9a-f]{10})` ")
_BOX = re.compile(r"^\s+- \[(?P<mark>[ xX])\] (?P<answer>\S+)\s*$")


def read_labels(sheet: str) -> dict[str, str]:
    """`row_id -> answer` for every question with exactly one ticked box. A
    question with none is skipped; one with two or more raises, since either
    reading would be a label nobody gave."""
    ticked: dict[str, list[str]] = {}
    row_id = None
    for line in sheet.splitlines():
        if m := _QUESTION.match(line):
            row_id = m["row_id"]
            ticked[row_id] = []
        elif (m := _BOX.match(line)) and row_id and m["mark"] in "xX":
            ticked[row_id].append(m["answer"])
    labels: dict[str, str] = {}
    for rid, answers in ticked.items():
        if len(answers) > 1:
            raise ValueError(f"row {rid} has {len(answers)} ticked boxes: {answers}")
        if answers:
            labels[rid] = answers[0]
    return labels


async def judge_rows(
    rows: list[dict], *, out: Path, repeats: int, arms: frozenset[str] | set[str]
) -> list[dict]:
    """Judge `rows` in order, appending each result to `out` as soon as it is
    done, so a run stopped by a billing or auth error keeps what it judged."""
    results = []
    out.write_text("")
    for row in rows:
        result = await judge_row(row, repeats=repeats, arms=arms)
        with out.open("a") as f:
            f.write(json.dumps(result) + "\n")
        results.append(result)
    return results


def main() -> None:
    """Judge the labelled rows of one half and write one JSON line per row.

    The held-out half is scored once, after the criteria and band are fixed on
    the tuning half; `--half held_out` is the only way to reach it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheet", type=Path, required=True)
    parser.add_argument("--rows", type=Path, required=True, help="candidates.jsonl")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--half", choices=["tuning", "held_out"], default="tuning")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--arms",
        nargs="+",
        choices=sorted(ARMS),
        default=sorted(ARMS),
        help="judges to run; arms run separately merge by row id",
    )
    parser.add_argument("--band", type=float, nargs=2, default=(0.3, 0.7))
    parser.add_argument(
        "--dry-run", action="store_true", help="count rows, call nothing"
    )
    args = parser.parse_args()

    labels = read_labels(args.sheet.read_text())
    rows = rows_to_judge(
        [
            {**r, "label": labels[r["row_id"]]}
            for r in map(json.loads, args.rows.read_text().splitlines())
            if r["row_id"] in labels and r["half"] == args.half
        ]
    )
    print(f"{len(rows)} labelled rows in the {args.half} half")
    if args.dry_run:
        return
    results = asyncio.run(
        judge_rows(rows, out=args.out, repeats=args.repeats, arms=set(args.arms))
    )
    print(json.dumps(score(results, half=args.half, band=tuple(args.band)), indent=1))


if __name__ == "__main__":
    main()
