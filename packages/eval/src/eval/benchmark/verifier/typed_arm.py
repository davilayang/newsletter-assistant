"""C+D typed-decompose arm for the decompose A/B (successor to PR #453).

The verifier is FROZEN at trust-then-verify + semantic entailment (the PR #453
winner). This arm changes only the DECOMPOSE: the sub-agent (C) types each claim
extractive|derived and (D) for a derived claim cites the FULL premise set the
synthesis rests on — not one "main point" line. The frozen entailment then checks
the claim against the union of its cited premises.

Two arms produced:
  typed          — typed decompose over raw citable units
  typed_decontext — typed decompose over decontextualised units (pronouns/anaphora
                    resolved so a cited premise stands alone under entailment)

Scored later against the immutable blind gold. Reuses arm_harness._entail so the
verify step is byte-identical to the frozen winner.
"""

import asyncio
import json
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from core.llm import call_structured

from eval.benchmark.verifier.arm_harness import (
    GOLD_DIR,
    _entail,
    build_citable_units,
    compose_ask_instruction,
)
from agent.tools.grounding import (
    classify_outcome,
    Claim,
    GroundedAnswer,
    verify_grounding,
    GroundingResult,
)

INF_INPUTS = GOLD_DIR / "gold_inputs_inferential.jsonl"
OUT = GOLD_DIR / "arm_runs_inferential"


class TypedClaim(BaseModel):
    text: str
    claim_type: Literal["extractive", "derived"] = "extractive"
    cited_indices: list[int] = Field(default_factory=list)


class TypedAnswer(BaseModel):
    rendered_answer: str = ""
    claims: list[TypedClaim] = Field(default_factory=list)


def compose_typed_instruction(question: str) -> str:
    # C+D decompose tail: type each claim, and for a DERIVED claim cite the full
    # premise set (every line the reasoning rests on) so the frozen entailment can
    # verify the synthesis against its actual support instead of one main-point line.
    base = compose_ask_instruction(question)
    return (
        base + "\n\nThe prior message's source lines are numbered `[i]`. Put your "
        "natural spoken reply in `rendered_answer`. In `claims`, list the factual "
        "claims it makes — keep this list SHORT (one per main point).\n\n"
        "For EACH claim set `claim_type`:\n"
        "- `extractive` — the claim restates something stated in a single source line. "
        "Cite that line (copy exact names/numbers into the claim text).\n"
        "- `derived` — the claim is REASONED or SYNTHESISED from the source (a property "
        "inferred, an implication drawn, a conclusion assembled from several lines). It "
        "is NOT in any one line. For a derived claim, cite EVERY line that is a premise "
        "of the reasoning — the FULL set the conclusion rests on. The claim must be "
        "fully entailed by the union of its cited premise lines; if some premise is not "
        "in the source, the claim is not supported — do not make it.\n\n"
        "If the answer is not in the source, leave claims empty — do not cite lines that "
        "don't actually answer the question."
    )


async def decontextualize(units: list[str]) -> list[str]:
    # Rewrite each numbered unit to stand alone (resolve pronouns/anaphora using
    # neighbours) so a cited premise is self-contained under entailment. One call per
    # doc; if the model changes the line count, fall back to raw units (safe: a bad
    # rewrite costs a possible over-refusal, never a false-ground).
    class _Units(BaseModel):
        lines: list[str]

    numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
    try:
        res, _ = await call_structured(
            content=numbered,
            instruction=(
                "Rewrite each numbered line to be self-contained: replace pronouns and "
                "vague references ('it', 'this approach', 'the second one') with the "
                "specific entity they refer to, using the surrounding lines as context. "
                "Do NOT add facts, merge, split, or reorder. Return exactly one rewritten "
                "line per input line, same order, in `lines`."
            ),
            schema=_Units,
            caller_name="verifier_decontext",
            max_completion_tokens=4000,
        )
        if len(res.lines) == len(units):
            return res.lines
    except Exception:
        pass
    return units


async def run_typed(decontext: bool) -> None:
    arm = "typed_decontext" if decontext else "typed"
    OUT.mkdir(exist_ok=True)
    rows = [json.loads(l) for l in INF_INPUTS.read_text().splitlines() if l.strip()]
    out_rows = []
    for n, row in enumerate(rows, 1):
        try:
            units = build_citable_units((GOLD_DIR / row["content_ref"]).read_text())
            if decontext:
                units = await decontextualize(units)
            numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
            t0 = time.monotonic()
            answer, _ = await call_structured(
                content=numbered,
                instruction=compose_typed_instruction(row["question"]),
                schema=TypedAnswer,
                caller_name="verifier_typed_arm",
            )
            dec_ms = int((time.monotonic() - t0) * 1000)
            # frozen verifier = trust-then-verify + semantic: entail each claim
            # against its cited units only.
            flags, sem_ms = [], 0
            for c in answer.claims:
                cited = [units[i] for i in c.cited_indices if 0 <= i < len(units)]
                ok, ms = await _entail(c.text, cited)
                flags.append(ok)
                sem_ms += ms
            g = [c for c, ok in zip(answer.claims, flags) if ok]
            u = [c for c, ok in zip(answer.claims, flags) if not ok]
            outcome = classify_outcome(GroundingResult(g, u))
        except Exception as exc:
            print(f"  [{n}/{len(rows)}] {row['instance_id']} FAILED: {exc}", flush=True)
            continue
        rec = {
            "instance_id": row["instance_id"],
            "kind": row["_kind"],
            "n_claims": len(answer.claims),
            "n_derived": sum(1 for c in answer.claims if c.claim_type == "derived"),
            "claims": [
                {
                    "text": c.text,
                    "claim_type": c.claim_type,
                    "cited_indices": c.cited_indices,
                }
                for c in answer.claims
            ],
            "outcome": outcome,
            "decompose_ms": dec_ms,
            "verify_ms": sem_ms,
        }
        out_rows.append(rec)
        print(
            f"  [{n}/{len(rows)}] {row['instance_id']} {row['_kind']:9} "
            f"{len(answer.claims)}cl/{rec['n_derived']}der  trust_sem={outcome}",
            flush=True,
        )
    (OUT / f"{arm}.jsonl").write_text("\n".join(json.dumps(r) for r in out_rows) + "\n")
    print(
        f"wrote arm_runs_inferential/{arm}.jsonl ({len(out_rows)} instances)",
        flush=True,
    )


if __name__ == "__main__":
    import sys

    decontext = len(sys.argv) > 1 and sys.argv[1] == "decontext"
    asyncio.run(run_typed(decontext=decontext))
