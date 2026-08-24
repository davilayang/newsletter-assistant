import json

from collections import Counter
from pathlib import Path

from core.grounding import build_citable_units
from core.grounding_format import format_numbered_source
from core.verification import RUBRIC, StatementVerdict

from eval.merge_gates.answer_faithfulness import load_cases, load_gold

FIXTURES = Path(__file__).parent / "fixtures"


def load_pilot_statements() -> list[dict]:
    with open(FIXTURES / "pilot_statements.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_pilot_gold() -> dict[int, StatementVerdict]:
    rows = [
        json.loads(line)
        for line in (FIXTURES / "pilot_gold.jsonl").read_text().splitlines()
        if line.strip()
    ]
    return ingest_ternary_verdicts(rows)


def load_screen_statements() -> list[dict]:
    with open(FIXTURES / "screen_statements.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_screen_gold() -> dict[int, StatementVerdict]:
    out: dict[int, StatementVerdict] = {}
    for line in (FIXTURES / "screen_gold.jsonl").read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["statement_id"]] = StatementVerdict(
                label=r["label"], leap_type=r.get("leap_type")
            )
    return out


def build_labeling_packet(statement: dict, question: str, units: list[str]) -> str:
    numbered = format_numbered_source(units)
    return (
        f"STATEMENT TO LABEL:\n{statement['statement_text']}\n\n"
        f"QUESTION THE STATEMENT ANSWERS:\n{question}\n\n"
        f"NUMBERED SOURCE:\n{numbered}"
    )


def packets_for_pilot() -> dict[int, str]:
    cases = load_cases()
    packets: dict[int, str] = {}
    for statement in load_pilot_statements():
        case = cases.get(statement["iid"])
        units = build_citable_units(case.content_md) if case else []
        q = case.question if case else ""
        packets[statement["pilot_id"]] = build_labeling_packet(statement, q, units)
    return packets


def ingest_ternary_verdicts(raw: list[dict]) -> dict[int, StatementVerdict]:
    return {
        r["pilot_id"]: StatementVerdict(
            label=r["label"],
            leap_type=r.get("leap_type"),
            hedge_quality=r.get("hedge_quality"),
        )
        for r in raw
    }


def cohen_kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    if n == 0:
        return 0.0
    labels = set(a) | set(b)
    po = sum(x == y for x, y in zip(a, b)) / n
    pe = sum((a.count(lbl) / n) * (b.count(lbl) / n) for lbl in labels)
    return (po - pe) / (1 - pe) if pe != 1 else 1.0


def ternary_agreement(
    labels_a: dict[int, StatementVerdict], labels_b: dict[int, StatementVerdict]
) -> dict:
    ids = sorted(set(labels_a) & set(labels_b))
    a = [labels_a[i].label for i in ids]
    b = [labels_b[i].label for i in ids]
    conf = Counter((labels_a[i].label, labels_b[i].label) for i in ids)
    return {
        "n": len(ids),
        "kappa": cohen_kappa(a, b),
        "raw_agreement": (sum(x == y for x, y in zip(a, b)) / len(ids)) if ids else 0.0,
        "confusion": {f"{x}->{y}": n for (x, y), n in conf.items()},
    }


__all__ = [
    "RUBRIC",
    "load_pilot_statements",
    "load_pilot_gold",
    "load_screen_statements",
    "load_screen_gold",
    "build_labeling_packet",
    "packets_for_pilot",
    "ingest_ternary_verdicts",
    "cohen_kappa",
    "ternary_agreement",
    "load_gold",
]
