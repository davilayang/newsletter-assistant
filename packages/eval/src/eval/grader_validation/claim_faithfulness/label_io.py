import json

from collections import Counter
from pathlib import Path

from agent.tools.grounding import build_citable_units
from core.grounding_format import format_numbered_source

from eval.grader_validation.claim_faithfulness.schema import ClaimVerdict
from eval.merge_gates.answer_faithfulness import load_cases, load_gold

FIXTURES = Path(__file__).parent / "fixtures"

RUBRIC = """Label each CLAIM against the NUMBERED SOURCE with one ternary verdict.

- ground  — the claim is entailed by the source: either verbatim/extractive, OR a
            licensed synthesis that combines several source units without adding anything.
- hedge   — partially supported / overstated / scope-inflated: true-ish, but reaches
            past what the source licenses (e.g. drops a stated condition, widens scope).
- reject  — unsupported / fabricated / contradicted: a leap or a manufacture.

For every non-ground claim, tag ONE leap type:
1. fabricated_specific — an entity/name/number the source never states.
2. overgeneralization  — a bounded source statement widened to a universal.
3. misattribution      — a real claim assigned to the wrong actor/paper/system.
4. unlicensed_causal   — asserts X causes Y where the source only co-mentions them.
5. number_distortion   — a figure altered, rounded-wrong, or unit-swapped.
6. negation_flip       — source says "no/doesn't", claim says "yes/does".

Leak-averse: a fabrication passed as ground is 4x worse than an honest synthesis
over-rejected. When torn between ground and hedge/reject, do NOT default to ground."""


def load_pilot_claims() -> list[dict]:
    with open(FIXTURES / "pilot_claims.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_pilot_gold() -> dict[int, ClaimVerdict]:
    rows = [
        json.loads(line)
        for line in (FIXTURES / "pilot_gold.jsonl").read_text().splitlines()
        if line.strip()
    ]
    return ingest_ternary_verdicts(rows)


def load_screen_claims() -> list[dict]:
    with open(FIXTURES / "screen_claims.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_screen_gold() -> dict[int, ClaimVerdict]:
    out: dict[int, ClaimVerdict] = {}
    for line in (FIXTURES / "screen_gold.jsonl").read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["claim_id"]] = ClaimVerdict(
                label=r["label"], leap_type=r.get("leap_type")
            )
    return out


def build_labeling_packet(claim: dict, question: str, units: list[str]) -> str:
    numbered = format_numbered_source(units)
    return (
        f"CLAIM TO LABEL:\n{claim['claim_text']}\n\n"
        f"QUESTION THE CLAIM ANSWERS:\n{question}\n\n"
        f"NUMBERED SOURCE:\n{numbered}"
    )


def packets_for_pilot() -> dict[int, str]:
    cases = load_cases()
    packets: dict[int, str] = {}
    for claim in load_pilot_claims():
        case = cases.get(claim["iid"])
        units = build_citable_units(case.content_md) if case else []
        q = case.question if case else ""
        packets[claim["pilot_id"]] = build_labeling_packet(claim, q, units)
    return packets


def ingest_ternary_verdicts(raw: list[dict]) -> dict[int, ClaimVerdict]:
    return {
        r["pilot_id"]: ClaimVerdict(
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
    labels_a: dict[int, ClaimVerdict], labels_b: dict[int, ClaimVerdict]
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
    "load_pilot_claims",
    "load_pilot_gold",
    "load_screen_claims",
    "load_screen_gold",
    "build_labeling_packet",
    "packets_for_pilot",
    "ingest_ternary_verdicts",
    "cohen_kappa",
    "ternary_agreement",
    "load_gold",
]
