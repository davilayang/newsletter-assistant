"""Stage-1 arm harness for the verifier-architecture decision (PR #453, DO-NOT-MERGE).

Runs the FROZEN sub-agent decompose ONCE per gold instance, then applies the four
align×verify variants + three trivial baselines to that single decompose output —
arms share the decompose and differ only in the verify step (Rule 5: run arms first,
label contested later; no gold labels touched here).

Arms:
  trust_lex     — cited units, lexical  (= the shipped verifier)
  verifyall_lex — whole source, lexical
  trust_sem     — cited units, semantic entailment
  verifyall_sem — whole source, semantic entailment
Baselines (zero LLM calls):
  always_speak / always_refuse / speak_iff_cited

Writes one arm_runs/<arm>.jsonl per arm (sub_agent_answer + verifier_output +
cost/latency). Gold labels are authored separately (Fable, blind); scoring is a later
join. Content is read from the frozen content/ snapshots, not a live store.
"""

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from agent.tools.grounding import (
    Claim,
    GroundedAnswer,
    GroundingResult,
    build_citable_units,
    classify_outcome,
    compose_ask_instruction,
    compose_grounded_instruction,
    verify_grounding,
)
from core.llm import call_structured

GOLD_DIR = Path(__file__).parent / "fixtures" / "gold"
ARM_RUNS = GOLD_DIR / "arm_runs"
ARMS = ["trust_lex", "verifyall_lex", "trust_sem", "verifyall_sem"]
BASELINES = ["always_speak", "always_refuse", "speak_iff_cited"]


class _Entail(BaseModel):
    entailed: bool
    reason: str


@dataclass
class InstanceRun:
    instance_id: str
    answer: GroundedAnswer
    units: list[str]
    decompose_ms: int


def load_instances(limit: int | None = None, strata: bool = False) -> list[dict]:
    rows = [
        json.loads(l)
        for l in (GOLD_DIR / "gold_inputs.jsonl").read_text().splitlines()
        if l.strip()
    ]
    if strata and limit:
        # dev slice: spread across shape + stratum so wiring is exercised on every kind
        by_key: dict[str, list[dict]] = {}
        for r in rows:
            by_key.setdefault(f"{r['stratum']}::{r['shape']}", []).append(r)
        picked, i = [], 0
        while len(picked) < limit and any(by_key.values()):
            for k in list(by_key):
                if by_key[k] and len(picked) < limit:
                    picked.append(by_key[k].pop())
        return picked
    return rows[:limit] if limit else rows


def _content(row: dict) -> str:
    return (GOLD_DIR / row["content_ref"]).read_text()


async def decompose(row: dict) -> InstanceRun:
    """Frozen sub-agent: the exact production decompose path (Rule: decompose held fixed)."""
    units = build_citable_units(_content(row))
    numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
    instruction = compose_grounded_instruction(compose_ask_instruction(row["question"]))
    t0 = time.monotonic()
    answer, _ = await call_structured(
        content=numbered,
        instruction=instruction,
        schema=GroundedAnswer,
        caller_name="verifier_arm_eval",
    )
    return InstanceRun(
        row["instance_id"], answer, units, int((time.monotonic() - t0) * 1000)
    )


async def _entail(claim_text: str, check_units: list[str]) -> tuple[bool, int]:
    if not check_units:
        return False, 0
    src = "\n".join(check_units)
    t0 = time.monotonic()
    res, _ = await call_structured(
        content=src,
        instruction=(
            "You verify grounding. Is the CLAIM fully entailed by the SOURCE below — "
            "supported either by an explicit statement or by a faithful inference the source "
            "warrants? Answer entailed=false if the claim overstates, changes the modality "
            "(correlation->causation, hedged->certain), or adds anything the source does not "
            f"support.\n\nCLAIM: {claim_text}"
        ),
        schema=_Entail,
        caller_name="verifier_arm_eval_entail",
    )
    return bool(res.entailed), int((time.monotonic() - t0) * 1000)


def _result(answer: GroundedAnswer, grounded_flags: list[bool]) -> GroundingResult:
    g = [c for c, ok in zip(answer.claims, grounded_flags) if ok]
    u = [c for c, ok in zip(answer.claims, grounded_flags) if not ok]
    return GroundingResult(g, u)


async def verify_arms(run: InstanceRun) -> dict:
    """Apply all 4 arms + 3 baselines to one decompose output."""
    ans, units = run.answer, run.units
    all_idx = list(range(len(units)))
    out: dict[str, dict] = {}

    # lexical arms (deterministic, free)
    trust_lex = verify_grounding(ans, units)
    verifyall_ans = GroundedAnswer(
        rendered_answer=ans.rendered_answer,
        claims=[Claim(text=c.text, cited_indices=all_idx) for c in ans.claims],
    )
    verifyall_lex = verify_grounding(verifyall_ans, units)
    out["trust_lex"] = {
        "outcome": classify_outcome(trust_lex),
        "latency_ms": 0,
        "entail_calls": 0,
    }
    out["verifyall_lex"] = {
        "outcome": classify_outcome(verifyall_lex),
        "latency_ms": 0,
        "entail_calls": 0,
    }

    # semantic arms (entailment per claim)
    sem_ms = 0
    trust_flags, vall_flags = [], []
    for c in ans.claims:
        cited = [units[i] for i in c.cited_indices if 0 <= i < len(units)]
        e1, m1 = await _entail(c.text, cited)
        e2, m2 = await _entail(c.text, units)
        trust_flags.append(e1)
        vall_flags.append(e2)
        sem_ms += m1 + m2
    out["trust_sem"] = {
        "outcome": classify_outcome(_result(ans, trust_flags)),
        "latency_ms": sem_ms,
        "entail_calls": 2 * len(ans.claims),
    }
    out["verifyall_sem"] = {
        "outcome": classify_outcome(_result(ans, vall_flags)),
        "latency_ms": sem_ms,
        "entail_calls": 2 * len(ans.claims),
    }

    # trivial baselines
    any_cited = any(c.cited_indices for c in ans.claims)
    out["always_speak"] = {"outcome": "grounded", "latency_ms": 0, "entail_calls": 0}
    out["always_refuse"] = {"outcome": "refuse", "latency_ms": 0, "entail_calls": 0}
    out["speak_iff_cited"] = {
        "outcome": "grounded" if any_cited else "refuse",
        "latency_ms": 0,
        "entail_calls": 0,
    }
    return out


async def run(limit: int | None = None, strata: bool = False) -> None:
    rows = load_instances(limit, strata)
    ARM_RUNS.mkdir(exist_ok=True)
    files = {a: (ARM_RUNS / f"{a}.jsonl").open("w") for a in ARMS + BASELINES}
    print(
        f"running {len(rows)} instances × {len(ARMS)} arms + {len(BASELINES)} baselines"
    )
    for n, row in enumerate(rows, 1):
        try:
            r = await decompose(row)
            arms = await verify_arms(r)
        except (
            Exception
        ) as exc:  # noqa: BLE001 — one bad instance must not kill the run
            print(
                f"  [{n}/{len(rows)}] {row['instance_id']} DECOMPOSE/VERIFY FAILED: {exc}"
            )
            continue
        claims = [
            {"text": c.text, "cited_indices": c.cited_indices} for c in r.answer.claims
        ]
        for arm, res in arms.items():
            files[arm].write(
                json.dumps(
                    {
                        "instance_id": r.instance_id,
                        "sub_agent_answer": {
                            "rendered_answer": r.answer.rendered_answer,
                            "claims": claims,
                        },
                        "verifier_output": {"outcome": res["outcome"]},
                        "decompose_ms": r.decompose_ms,
                        "verify_ms": res["latency_ms"],
                        "entail_calls": res["entail_calls"],
                    }
                )
                + "\n"
            )
        print(
            f"  [{n}/{len(rows)}] {r.instance_id}: {r.answer.claims and len(r.answer.claims)}cl "
            f"{ {a: arms[a]['outcome'][:4] for a in ARMS} }"
        )
    for f in files.values():
        f.close()
    print(f"wrote arm_runs/*.jsonl for {len(ARMS) + len(BASELINES)} arms")


if __name__ == "__main__":
    import sys

    lim = int(sys.argv[1]) if len(sys.argv) > 1 else None
    asyncio.run(run(limit=lim, strata=bool(lim)))
