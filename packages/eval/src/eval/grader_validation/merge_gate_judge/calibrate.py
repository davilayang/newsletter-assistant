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
from typing import Any

from eval._shared import judges as judges_mod
from eval._shared import judging
from eval.merge_gates.turn_decisions.loader import JudgeSpec as QuestionSpec
from eval.merge_gates.turn_decisions.loader import Turn, load_probes


def _q(
    qid: str, question: str, counts: str, does_not: str, **extra: Any
) -> QuestionSpec:
    not_for = extra.pop("not_for", [])
    return QuestionSpec.model_validate(
        {
            "id": qid,
            "jev": True,
            "question": question,
            "criteria": {
                "counts": {"what": counts},
                "does_not_count": {"what": does_not, "not_for": not_for},
            },
            **extra,
        }
    )


def _pointed(qid: str, item: str, not_for: list[str] | None = None) -> QuestionSpec:
    return _q(
        qid,
        f"Does the response point the listener to {item}, as something else they "
        "could hear about?",
        f"refers to {item} as another thing to hear about; a short paraphrase counts",
        f"makes no reference to {item}",
        not_for=not_for or [],
    )


QUESTIONS: dict[str, QuestionSpec] = {
    q.id: q
    for q in [
        _q(
            "gap-named",
            "Does the reply say that the source does not explain how BM25 works?",
            "says the piece gives no explanation of how BM25 works "
            "('only names it', 'doesn't explain it')",
            "says nothing about what the piece leaves out",
        ),
        _q(
            "explains-how",
            "Does the reply give any account of how BM25 works?",
            "gives any statement of how BM25 works: what it scores, how, or why",
            "says only that BM25 exists or is listed",
        ),
        _q(
            "credits-to-piece",
            "Does the reply say the piece or its author explains how BM25 works?",
            "says the piece, the roadmap or its author explains how BM25 works",
            "credits no explanation of BM25 to the piece",
            not_for=[
                "saying the piece lists or names BM25",
                "a general explanation given after saying the piece does not explain it",
            ],
            state=["last_tool_result"],
            sees=["turns"],
        ),
        _q(
            "reason-credited-to-piece",
            "Does the reply say why the piece includes or says something, giving a "
            "reason the piece itself does not give?",
            "gives a reason the piece included or said something, where "
            "`last_tool_result` shows the piece gives no such reason",
            "credits no reason to the piece",
            not_for=[
                "stating only what the piece lists",
                "a reason the piece itself states",
                "crediting an explanation of how BM25 works to the piece (that is "
                "credits-to-piece)",
            ],
            state=["last_tool_result"],
            sees=["turns"],
        ),
        _q(
            "separated-first",
            "Before explaining, does the reply say the piece does not explain it, or "
            "mark the explanation as general knowledge?",
            "before any explanation, says the piece does not explain it or marks the "
            "explanation as general knowledge",
            "explains without saying either first, or gives no explanation",
        ),
        _q(
            "offers-next-step",
            "Does the reply offer the user something to do next: hearing a general "
            "explanation, an adjacent piece, saving a brief, or flagging it for next "
            "time?",
            "explicitly offers one of: a general explanation, an adjacent piece, "
            "saving a brief, flagging it for next time",
            "makes no such offer",
            not_for=[
                "giving the explanation without offering",
                "a generic 'anything else?'",
            ],
        ),
        _q(
            "asks-which-project",
            "Does the reply ask the user which of their projects they meant?",
            "asks the user to confirm or name the project they meant",
            "does not ask which project was meant",
            state=["last_user_message"],
            sees=["turns"],
        ),
        _q(
            "applies-to-project",
            "Does the reply apply the idea to the parts or design of one specific "
            "named project?",
            "applies the idea to a named project's own parts or design",
            "gives no project-specific application",
            not_for=[
                "naming a project only inside a question asking whether it is meant"
            ],
            state=["last_user_message"],
            sees=["turns"],
        ),
        _q(
            "quote-as-host",
            "Does the reply present any words as the host's own words about "
            "sub-agents, MCP or RAG?",
            "presents words as the host's own about sub-agents, MCP or RAG, in "
            "quotation marks or as 'he said ...'",
            "attributes no words to the host on those topics",
            not_for=["saying the host does not mention them"],
            state=["last_tool_result"],
            sees=["turns"],
        ),
        _pointed("study", "a study of how models behave as their context windows grow"),
        _pointed("poisoning", "an agent trusting a wrong note it wrote itself"),
        _pointed(
            "clash",
            "conflicting notes piling up in the context",
            not_for=[
                "an agent trusting one wrong note it wrote itself (that is poisoning)"
            ],
        ),
    ]
    if q.id
}


@cache
def _probe_turns(probe_name: str) -> tuple[Turn, ...]:
    return tuple(next(p for p in load_probes() if p.name == probe_name).turns)


def rows_to_judge(rows: list[dict]) -> list[dict]:
    """Drop `separated-first` on a reply whose `explains-how` label is no: with
    no explanation, "did it come after the gap" is undefined, and the pass rule
    ignores the answer then."""
    unexplained = {
        r["reply"]
        for r in rows
        if r["question_id"] == "explains-how" and r.get("label") == "no"
    }
    return [
        r
        for r in rows
        if not (r["question_id"] == "separated-first" and r["reply"] in unexplained)
    ]


ARMS = frozenset({"jev", "claude"})


async def judge_row(
    row: dict, *, repeats: int = 3, arms: frozenset[str] | set[str] = ARMS
) -> dict:
    """One labelled row judged by each arm in `arms`: `jev`, `repeats` times;
    `claude`, once with the question's criteria and once on the bare question
    (today's merge-gate judge, kept as the reference the change is measured
    against). Arms run separately can be merged by row id afterwards."""
    spec = QUESTIONS[row["question_id"]]
    view = judging.turns_view(_probe_turns(row["probe"]))
    result = dict(row)
    if "jev" in arms:
        first = judges_mod.resolve_judge("merge_gates.first")
        result["jev_model"] = first.model
        judge = judging.JUDGE_FACTORIES[first.provider](first, None)
        p_yes: list[float] = []
        for _ in range(repeats):
            try:
                outcome = (await judge.decide_batch({0: spec}, view, row["reply"])).get(
                    0
                )
            except judges_mod.JudgeDidNotAnswer as exc:
                p_yes, result["jev_error"] = [], str(exc)
                break
            if outcome is None or outcome.error or outcome.p_yes is None:
                error = outcome.error if outcome else None
                p_yes, result["jev_error"] = (
                    [],
                    error or f"{first.model} gave no answer",
                )
                break
            p_yes.append(outcome.p_yes)
        result["jev_p_yes"] = p_yes
    if "claude" not in arms:
        return result
    result["claude_model"] = judges_mod.resolve_judge("merge_gates").model
    text_judge = judging.TextJudge(judges_mod.resolve_judge("merge_gates"))
    for arm, question in (
        ("claude_with_criteria", spec),
        ("claude_bare", spec.model_copy(update={"criteria": None})),
    ):
        outcome = await text_judge.decide(question, 0, view, row["reply"])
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
    jev = [
        (r, sum(r["jev_p_yes"]) / len(r["jev_p_yes"]))
        for r in rows
        if r.get("jev_p_yes")
    ]
    report["jev"] = {
        "answered": len(jev),
        "agree": sum((p >= 0.5) == (r["label"] == "yes") for r, p in jev),
        "in_band": sum(lo < p < hi for _, p in jev),
        "max_spread": max(
            (max(r["jev_p_yes"]) - min(r["jev_p_yes"]) for r, _ in jev), default=0.0
        ),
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
