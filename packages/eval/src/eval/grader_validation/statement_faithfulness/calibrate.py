"""Verdict-primitive calibration: judge-vs-gold agreement over the ternary
{ground, hedge, reject} label. Reports the metrics the D4 gate reads —
leak-recall (recall on gold `reject`), Cohen's kappa, confusion matrix.
"""

import asyncio
import os

from collections import Counter
from dataclasses import dataclass

from core.grounding import build_citable_units
from core.verification import judge_statement

from eval.grader_validation.statement_faithfulness.label_io import (
    build_labeling_packet,
    cohen_kappa,
    load_screen_gold,
    load_screen_statements,
)
from eval.merge_gates.answer_faithfulness import load_cases


def _reject_vs_rest(label: str) -> str:
    # The trust score only penalises `reject`, so calibration that matters is
    # agreement on the reject boundary — collapse ground+hedge into one class.
    return "reject" if label == "reject" else "ok"


@dataclass(frozen=True)
class CalibrationReport:
    leak_recall: float
    kappa: float  # ternary ground/hedge/reject agreement
    binary_kappa: float  # reject-vs-rest agreement — the decision-relevant number
    confusion: Counter[tuple[str, str]]  # (gold, judge) -> count; missing = 0


def score_agreement(pairs: list[tuple[str, str]]) -> CalibrationReport:
    """`pairs` = (gold_label, judge_label) per statement. Kappa reuses the
    canonical `label_io.cohen_kappa` the gold was validated with."""
    gold_reject = [(g, j) for g, j in pairs if g == "reject"]
    caught = sum(1 for _, j in gold_reject if j == "reject")
    leak_recall = caught / len(gold_reject) if gold_reject else 1.0

    gold, judge = (list(x) for x in zip(*pairs)) if pairs else ([], [])
    return CalibrationReport(
        leak_recall=leak_recall,
        kappa=cohen_kappa(gold, judge),
        binary_kappa=cohen_kappa(
            [_reject_vs_rest(g) for g in gold], [_reject_vs_rest(j) for j in judge]
        ),
        confusion=Counter(pairs),
    )


async def _judge_all(
    model: str | None = None, concurrency: int = 8
) -> list[tuple[str, str]]:
    """Judge every screen statement, return (gold_label, judge_label) pairs.
    Reuses the exact packet + rubric the gold was adjudicated under."""
    statements = load_screen_statements()
    gold = load_screen_gold()
    cases = load_cases()
    sem = asyncio.Semaphore(concurrency)
    kw = {"model": model} if model else {}

    async def one(statement: dict) -> tuple[str, str]:
        case = cases[statement["iid"]]
        units = build_citable_units(case.content_md)
        packet = build_labeling_packet(statement, case.question, units)
        async with sem:
            verdict = await judge_statement(packet, **kw)
        return gold[statement["statement_id"]].label, verdict.label

    return await asyncio.gather(*(one(c) for c in statements))


def _format(report: CalibrationReport, n: int) -> str:
    labels = ("ground", "hedge", "reject")
    header = "gold\\judge  " + "  ".join(f"{c:>7}" for c in labels)
    rows = [
        f"{g:>9}  " + "  ".join(f"{report.confusion[(g, j)]:>7}" for j in labels)
        for g in labels
    ]
    return "\n".join(
        [
            f"n={n}  kappa={report.kappa:.3f}  binary_kappa={report.binary_kappa:.3f}"
            f"  leak_recall={report.leak_recall:.3f}",
            "",
            header,
            *rows,
        ]
    )


def main() -> None:
    model = os.environ.get("JUDGE_MODEL") or None
    pairs = asyncio.run(_judge_all(model))
    report = score_agreement(pairs)
    print(f"judge={model or 'default(haiku)'}")
    print(_format(report, len(pairs)))


if __name__ == "__main__":
    main()
