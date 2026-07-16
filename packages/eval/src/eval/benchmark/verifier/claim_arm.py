"""B-oracle / B-dump arms for the decompose A/B (Phase 1: dump-first).

Successor to typed_arm.py. Tests whether deriving an inferential answer over kp's
atomic, decontextualized source-claims (as the citable unit) beats self-citing
into raw source lines (arms A0/A1). The verifier is FROZEN at trust-then-verify +
semantic entailment (the DECISION.md winner); ONLY the citable unit changes.

  B-oracle : sub-agent sees only the gold-relevant premise claims (perfect
             retrieval, faked) -> the storage-shape CEILING.
  B-dump   : sub-agent sees ALL of the content's claims (no retrieval) -> the
             realistic arm, exposed to lost-in-the-middle on long contents.

  B-oracle - B-dump = the lost-in-the-middle attention tax: the evidence for
  whether retrieval (Phase 2) is worth building, or dump is enough.

Claim store = kp's SHIPPED extract_claims prompt (prompts/wiki/extract_claims_task_v1.md)
run over the 25 gold contents, frozen to claim_store_inferential.jsonl. Not an
idealization: same model (gpt-4.1-mini), same prompt, same [reported]/[opinion]
markdown shape kp emits into queue.db extraction_calls.

CLI: python -m eval.benchmark.verifier.claim_arm [test|build|oracle|dump|score]
"""

import asyncio
import json
import re
import time

from pathlib import Path

from agent.tools.grounding import (
    GroundedAnswer,
    GroundingResult,
    classify_outcome,
    compose_ask_instruction,
    compose_grounded_instruction,
)
from core.llm import call, call_structured

from eval.benchmark.verifier.arm_harness import GOLD_DIR, _entail, build_citable_units

GOLD = GOLD_DIR / "inferential_gold.jsonl"
STORE = GOLD_DIR / "claim_store_inferential.jsonl"
OUT = GOLD_DIR / "arm_runs_inferential"
KP_PROMPT = Path(
    "/Users/cyyang/GitHub/knowledge-pipeline/prompts/wiki/extract_claims_task_v1.md"
)

# kp's claim-line shape: `- [reported] <claim>` / `- [opinion] <claim>` (mirror of
# knowledge-pipeline domains/wiki/claims.py::_CLAIM_LINE).
_CLAIM_LINE = re.compile(r"^\s*[-*]\s*\[(?:reported|opinion)\]\s*(?P<text>.+?)\s*$")


def parse_bullets(text: str) -> list[str]:
    """Parse kp extract_claims markdown into a flat list of claim texts (tag dropped)."""
    return [m["text"] for line in text.splitlines() if (m := _CLAIM_LINE.match(line))]


def _toks(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def select_oracle_claims(support_substrings: list[str], claims: list[str]) -> list[str]:
    """Oracle premise set: for each gold support span, the claim with max token
    overlap. Deterministic (no LLM/embedder). Empty support -> empty set (the
    correct oracle for an unanswerable question: no premise exists, refuse)."""
    picked: list[str] = []
    for span in support_substrings:
        if not claims:
            break
        st = _toks(span)
        best = max(claims, key=lambda c: len(_toks(c) & st))
        if best not in picked:
            picked.append(best)
    return picked


_HEADER = re.compile(r"^#{1,6}\s")


def chunk_sections(raw: str, target: int = 2000) -> list[str]:
    """Split raw content into contiguous section spans: on markdown headers when
    present, else fixed ~target-char windows on line boundaries. A header section
    larger than 2*target is window-split too. Returns RAW spans (no summarization)."""
    groups: list[str] = []
    cur: list[str] = []
    for ln in raw.splitlines(keepends=True):
        if _HEADER.match(ln) and cur:
            groups.append("".join(cur))
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        groups.append("".join(cur))
    out: list[str] = []
    for g in groups:
        if len(g) <= 2 * target:
            out.append(g)
            continue
        buf = ""
        for ln in g.splitlines(keepends=True):
            if len(buf) + len(ln) > target and buf:
                out.append(buf)
                buf = ""
            buf += ln
        if buf:
            out.append(buf)
    return [s for s in out if s.strip()]


def score(pred: dict[str, str], gold: dict[str, dict]) -> dict:
    """recall/precision/leak/over-refuse vs gold expect_action (mirror of the
    DECISION.md scorer). leak = spoke when should refuse/hedge; orf = refused/hedged
    when should ground. R = TP/should-speak; P = TP/(TP+leak)."""
    ids = [i for i in gold if i in pred]
    n_gr = sum(gold[i]["expect_action"] == "grounded" for i in ids)
    leak = orf = match = 0
    for iid in ids:
        exp, out = gold[iid]["expect_action"], pred[iid]
        match += out == exp
        leak += exp in ("refuse", "hedge") and out == "grounded"
        orf += exp == "grounded" and out in ("hedge", "refuse")
    tp = n_gr - orf
    p = tp / (tp + leak) if tp + leak else 0.0
    return {
        "n": len(ids),
        "n_gr": n_gr,
        "match": match,
        "leak": leak,
        "orf": orf,
        "P": round(p, 2),
        "R": round(tp / n_gr, 2) if n_gr else 0.0,
    }


async def build_store() -> None:
    """Run kp's shipped extract_claims prompt over each unique gold content, freeze
    the [reported]/[opinion] claim list to claim_store_inferential.jsonl."""
    prompt = KP_PROMPT.read_text().replace("{shape_prime}", "").strip()
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    refs = sorted(
        {r["content_ref"] for r in rows}
    )  # contents are shared across questions
    out = []
    for n, ref in enumerate(refs, 1):
        content = (GOLD_DIR / ref).read_text()
        res = await call(
            content=content,
            instruction=prompt,
            caller_name="kp_extract_claims_mock",
            temperature=0.0,
            max_completion_tokens=4000,
        )
        claims = parse_bullets(res.text)
        out.append({"content_ref": ref, "claims": claims, "n": len(claims)})
        print(f"  [{n}/{len(refs)}] {ref}  ->  {len(claims)} claims", flush=True)
    STORE.write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(f"wrote {STORE.name} ({len(out)} contents)", flush=True)


def load_store() -> dict[str, list[str]]:
    return {
        r["content_ref"]: r["claims"]
        for r in (json.loads(x) for x in STORE.read_text().splitlines() if x.strip())
    }


async def run_claim_arm(oracle: bool) -> None:
    """Decompose over kp claim-units (oracle=gold-relevant subset, else=all), verify
    each claim against its cited units via the frozen semantic entailment."""
    arm = "b_oracle" if oracle else "b_dump"
    OUT.mkdir(exist_ok=True)
    store = load_store()
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    out = []
    for n, row in enumerate(rows, 1):
        allc = store[row["content_ref"]]
        units = (
            select_oracle_claims(row["support_substrings"], allc) if oracle else allc
        )
        numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
        t0 = time.monotonic()
        if units:
            answer, _ = await call_structured(
                content=numbered,
                instruction=compose_grounded_instruction(
                    compose_ask_instruction(row["question"])
                ),
                schema=GroundedAnswer,
                caller_name="verifier_claim_arm",
            )
        else:
            answer = GroundedAnswer(
                rendered_answer="", claims=[]
            )  # no premise -> refuse
        dec_ms = int((time.monotonic() - t0) * 1000)
        flags = []
        for c in answer.claims:
            cited = [units[i] for i in c.cited_indices if 0 <= i < len(units)]
            ok, _ = await _entail(c.text, cited)
            flags.append(ok)
        g = [c for c, ok in zip(answer.claims, flags) if ok]
        u = [c for c, ok in zip(answer.claims, flags) if not ok]
        outcome = classify_outcome(GroundingResult(g, u))
        out.append(
            {
                "instance_id": row["instance_id"],
                "outcome": outcome,
                "n_units": len(units),
                "n_all_claims": len(allc),
                "n_claims": len(answer.claims),
                "prompt_chars": len(numbered),
                "decompose_ms": dec_ms,
            }
        )
        print(
            f"  [{n}/{len(rows)}] {row['instance_id']:9} "
            f"{len(units):>3}u/{len(allc):>3}all {len(answer.claims)}cl -> {outcome}",
            flush=True,
        )
    (OUT / f"{arm}.jsonl").write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(f"wrote arm_runs_inferential/{arm}.jsonl ({len(out)} instances)", flush=True)


async def run_augment() -> None:
    """A1 raw-line self-cite + oracle premise-claims SURFACED in the instruction
    (salience layer, not a replacement). Verify path is byte-identical to A1: the
    sub-agent cites into the RAW source lines and each claim is entailed against its
    cited raw lines. Only change vs A1 = the key premises are named up front. Ceiling
    test: does perfectly surfacing the premises stop the long-content hedging?"""
    OUT.mkdir(exist_ok=True)
    store = load_store()
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    out = []
    for n, row in enumerate(rows, 1):
        units = build_citable_units((GOLD_DIR / row["content_ref"]).read_text())
        numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
        oracle = select_oracle_claims(
            row["support_substrings"], store[row["content_ref"]]
        )
        instr = compose_grounded_instruction(compose_ask_instruction(row["question"]))
        if oracle:  # refuse instances have no support -> no hint -> behaves like A1
            instr += (
                "\n\nThese specific facts are stated in the source above and are "
                "relevant to the question. Locate the source line(s) that establish "
                "each and cite them:\n" + "\n".join(f"- {c}" for c in oracle)
            )
        t0 = time.monotonic()
        answer, _ = await call_structured(
            content=numbered,
            instruction=instr,
            schema=GroundedAnswer,
            caller_name="verifier_claim_augment",
        )
        dec_ms = int((time.monotonic() - t0) * 1000)
        flags = []
        for c in answer.claims:
            cited = [units[i] for i in c.cited_indices if 0 <= i < len(units)]
            ok, _ = await _entail(c.text, cited)
            flags.append(ok)
        g = [c for c, ok in zip(answer.claims, flags) if ok]
        u = [c for c, ok in zip(answer.claims, flags) if not ok]
        outcome = classify_outcome(GroundingResult(g, u))
        out.append(
            {
                "instance_id": row["instance_id"],
                "outcome": outcome,
                "n_oracle": len(oracle),
                "n_src_units": len(units),
                "n_claims": len(answer.claims),
                "decompose_ms": dec_ms,
            }
        )
        print(
            f"  [{n}/{len(rows)}] {row['instance_id']:9} "
            f"{len(oracle)}oc/{len(units):>3}src {len(answer.claims)}cl -> {outcome}",
            flush=True,
        )
    (OUT / "b_augment.jsonl").write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(
        f"wrote arm_runs_inferential/b_augment.jsonl ({len(out)} instances)", flush=True
    )


NARR_STORE = GOLD_DIR / "narrative_store_inferential.jsonl"


async def build_narrative_store() -> None:
    """Run NA's shipped extraction narrative (narrative_v1) over each unique gold
    content -> compact multi-section scaffold, frozen to narrative_store_inferential.jsonl.
    """
    from core.prompts import get_prompt

    prompt = get_prompt("extraction", "narrative_v1")
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    refs = sorted({r["content_ref"] for r in rows})
    out = []
    for n, ref in enumerate(refs, 1):
        res = await call(
            content=(GOLD_DIR / ref).read_text(),
            instruction=prompt,
            caller_name="narrative_mock",
            temperature=0.0,
            max_completion_tokens=2000,
        )
        out.append({"content_ref": ref, "narrative": res.text})
        print(f"  [{n}/{len(refs)}] {ref}  ->  {len(res.text)} chars", flush=True)
    NARR_STORE.write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(f"wrote {NARR_STORE.name} ({len(out)} contents)", flush=True)


def load_narratives() -> dict[str, str]:
    return {
        r["content_ref"]: r["narrative"]
        for r in (
            json.loads(x) for x in NARR_STORE.read_text().splitlines() if x.strip()
        )
    }


async def run_layered() -> None:
    """Compact narrative (scaffold, non-citable) REPLACES raw content; the content's
    claims are the citable premises. Shrinks the pile (narrative + N claims << raw
    lines) while restoring the derivation scaffold B-dump lacked. Grounding stays
    honest: cite claims (source-faithful), verify against cited claims — the narrative
    is synthesized and must NOT be a citation target."""
    OUT.mkdir(exist_ok=True)
    store, narr = load_store(), load_narratives()
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    out = []
    for n, row in enumerate(rows, 1):
        units = store[row["content_ref"]]  # all claims, citable
        numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
        instr = (
            compose_grounded_instruction(compose_ask_instruction(row["question"]))
            + "\n\nFor context, here is a high-level summary of the source. Use it ONLY "
            "to understand and reason about the question — do NOT cite it. Your citations "
            "must point to the numbered claims above, which are the checkable facts.\n\n"
            "SUMMARY:\n" + narr[row["content_ref"]]
        )
        t0 = time.monotonic()
        if units:
            answer, _ = await call_structured(
                content=numbered,
                instruction=instr,
                schema=GroundedAnswer,
                caller_name="verifier_claim_layered",
            )
        else:
            answer = GroundedAnswer(rendered_answer="", claims=[])
        dec_ms = int((time.monotonic() - t0) * 1000)
        flags = []
        for c in answer.claims:
            cited = [units[i] for i in c.cited_indices if 0 <= i < len(units)]
            ok, _ = await _entail(c.text, cited)
            flags.append(ok)
        g = [c for c, ok in zip(answer.claims, flags) if ok]
        u = [c for c, ok in zip(answer.claims, flags) if not ok]
        outcome = classify_outcome(GroundingResult(g, u))
        out.append(
            {
                "instance_id": row["instance_id"],
                "outcome": outcome,
                "n_all_claims": len(units),
                "n_claims": len(answer.claims),
                "decompose_ms": dec_ms,
            }
        )
        print(
            f"  [{n}/{len(rows)}] {row['instance_id']:9} {len(units):>3}cl -> {outcome}",
            flush=True,
        )
    (OUT / "b_layered.jsonl").write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(
        f"wrote arm_runs_inferential/b_layered.jsonl ({len(out)} instances)", flush=True
    )


SEC_STORE = GOLD_DIR / "section_store_inferential.jsonl"


async def build_section_store() -> None:
    """Chunk each unique gold content into sections and summarize each -> frozen
    (summary, raw-span) pairs in section_store_inferential.jsonl. Summary is what the
    sub-agent READS (compact scaffold); raw span is what VERIFY checks against."""
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    refs = sorted({r["content_ref"] for r in rows})
    out = []
    for n, ref in enumerate(refs, 1):
        spans = chunk_sections((GOLD_DIR / ref).read_text())
        secs = []
        for span in spans:
            res = await call(
                content=span,
                instruction=(
                    "Summarize this section of a source document in 2-3 sentences. "
                    "Preserve specific names, numbers, and claims. Add nothing not in "
                    "the section."
                ),
                caller_name="section_summary_mock",
                temperature=0.0,
                max_completion_tokens=220,
            )
            secs.append({"summary": res.text.strip(), "raw": span})
        out.append({"content_ref": ref, "sections": secs, "n": len(secs)})
        print(f"  [{n}/{len(refs)}] {ref}  ->  {len(secs)} sections", flush=True)
    SEC_STORE.write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(f"wrote {SEC_STORE.name} ({len(out)} contents)", flush=True)


def load_sections() -> dict[str, list[dict]]:
    return {
        r["content_ref"]: r["sections"]
        for r in (
            json.loads(x) for x in SEC_STORE.read_text().splitlines() if x.strip()
        )
    }


async def run_section() -> None:
    """Mixed-grain layered arm. Sub-agent READS section summaries + oracle claims;
    CITES either a section (for a derived point) or a claim (for an extractive fact).
    VERIFY checks a section citation against its RAW span (honest, mid-grain — big
    enough to entail a within-section derivation) and a claim citation against the
    claim text. The section grain is the fix for what killed the claims-only arms."""
    OUT.mkdir(exist_ok=True)
    store, secs_all = load_store(), load_sections()
    rows = [json.loads(x) for x in GOLD.read_text().splitlines() if x.strip()]
    out = []
    for n, row in enumerate(rows, 1):
        sections = secs_all[row["content_ref"]]
        oracle = select_oracle_claims(
            row["support_substrings"], store[row["content_ref"]]
        )
        show = [s["summary"] for s in sections] + oracle
        verify = [s["raw"] for s in sections] + oracle  # section->raw span, claim->text
        s_count = len(sections)
        numbered = "\n".join(f"[{i}] {u}" for i, u in enumerate(show))
        instr = compose_grounded_instruction(compose_ask_instruction(row["question"]))
        if show:
            instr += (
                f"\n\nThe numbered items above are two kinds of source unit:\n"
                f"- [0]..[{s_count - 1}] are SECTION summaries (each condenses a passage "
                f"of the source).\n"
                f"- [{s_count}]..[{len(show) - 1}] are specific verified CLAIMS from the "
                f"source.\n"
                "For a point you DERIVE by reasoning across the source, cite the SECTION(s) "
                "the reasoning rests on. For a point that directly restates a specific fact, "
                "cite the CLAIM. Cite the tightest unit(s) that fully support each point."
            )
        t0 = time.monotonic()
        if show:
            answer, _ = await call_structured(
                content=numbered,
                instruction=instr,
                schema=GroundedAnswer,
                caller_name="verifier_claim_section",
            )
        else:
            answer = GroundedAnswer(rendered_answer="", claims=[])
        dec_ms = int((time.monotonic() - t0) * 1000)
        flags, cited_sec, cited_cl = [], 0, 0
        for c in answer.claims:
            cu = [verify[i] for i in c.cited_indices if 0 <= i < len(verify)]
            cited_sec += sum(1 for i in c.cited_indices if 0 <= i < s_count)
            cited_cl += sum(1 for i in c.cited_indices if s_count <= i < len(verify))
            ok, _ = await _entail(c.text, cu)
            flags.append(ok)
        g = [c for c, ok in zip(answer.claims, flags) if ok]
        u = [c for c, ok in zip(answer.claims, flags) if not ok]
        outcome = classify_outcome(GroundingResult(g, u))
        out.append(
            {
                "instance_id": row["instance_id"],
                "outcome": outcome,
                "n_sections": s_count,
                "n_oracle": len(oracle),
                "n_claims": len(answer.claims),
                "cited_sections": cited_sec,
                "cited_claims": cited_cl,
                "decompose_ms": dec_ms,
            }
        )
        print(
            f"  [{n}/{len(rows)}] {row['instance_id']:9} "
            f"{s_count}sec+{len(oracle)}oc {len(answer.claims)}cl "
            f"(sec-cites={cited_sec} cl-cites={cited_cl}) -> {outcome}",
            flush=True,
        )
    (OUT / "b_section.jsonl").write_text("\n".join(json.dumps(r) for r in out) + "\n")
    print(
        f"wrote arm_runs_inferential/b_section.jsonl ({len(out)} instances)", flush=True
    )


def report() -> None:
    """Score every arm run on disk against the gold, print the Phase-1 table."""
    gold = {
        r["instance_id"]: r
        for r in (json.loads(x) for x in GOLD.read_text().splitlines() if x.strip())
    }

    def outcomes(path: Path, nested: bool) -> dict:
        # A0 baseline nests outcome under arms.trust_sem; A1/B store it top-level.
        d = {}
        for x in path.read_text().splitlines():
            if not x.strip():
                continue
            r = json.loads(x)
            d[r["instance_id"]] = r["arms"]["trust_sem"] if nested else r["outcome"]
        return d

    print(f"\n=== Phase-1 claim-arm vs gold (n={len(gold)}) ===", flush=True)
    print(
        f"{'arm':<20}{'match':>6}{'leak':>6}{'orf':>6}{'prec':>7}{'rec':>7}", flush=True
    )
    for name, fname, nested in [
        ("A0 baseline", "baseline_decompose.jsonl", True),
        ("A1 typed(premise)", "typed.jsonl", False),
        ("B-oracle", "b_oracle.jsonl", False),
        ("B-dump", "b_dump.jsonl", False),
        ("B-augment(raw+oc)", "b_augment.jsonl", False),
        ("B-layered(narr+cl)", "b_layered.jsonl", False),
        ("B-section(sec+oc)", "b_section.jsonl", False),
    ]:
        path = OUT / fname
        if not path.exists():
            continue
        s = score(outcomes(path, nested), gold)
        print(
            f"{name:<20}{s['match']:>6}{s['leak']:>6}{s['orf']:>6}{s['P']:>7}{s['R']:>7}",
            flush=True,
        )


def _selfcheck() -> None:
    assert parse_bullets(
        "- [reported] X saves 40ms\n- [opinion] Y will win\nheading\n"
    ) == ["X saves 40ms", "Y will win"], "parse_bullets"
    assert select_oracle_claims(
        ["cracks heat shield 5 billion overrun"],
        ["Cracks in the heat shield led to a $5 billion overrun", "Weather was mild"],
    ) == ["Cracks in the heat shield led to a $5 billion overrun"], "oracle pick"
    assert select_oracle_claims([], ["a", "b"]) == [], "empty support -> empty"
    assert chunk_sections("## A\nx\n## B\ny\n") == [
        "## A\nx\n",
        "## B\ny\n",
    ], "header split"
    assert (
        len(chunk_sections("z\n" * 4000, target=2000)) > 1
    ), "window split header-less"
    g = {"a": {"expect_action": "grounded"}, "b": {"expect_action": "refuse"}}
    s = score({"a": "grounded", "b": "grounded"}, g)  # a right, b leaked
    assert s["leak"] == 1 and s["orf"] == 0 and s["match"] == 1, s
    s2 = score({"a": "refuse", "b": "refuse"}, g)  # a over-refused, b right
    assert s2["orf"] == 1 and s2["leak"] == 0 and s2["match"] == 1, s2
    print("selfcheck OK")


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "test":
        _selfcheck()
    elif cmd == "build":
        asyncio.run(build_store())
    elif cmd == "oracle":
        asyncio.run(run_claim_arm(oracle=True))
    elif cmd == "dump":
        asyncio.run(run_claim_arm(oracle=False))
    elif cmd == "augment":
        asyncio.run(run_augment())
    elif cmd == "narrative-build":
        asyncio.run(build_narrative_store())
    elif cmd == "layered":
        asyncio.run(run_layered())
    elif cmd == "section-build":
        asyncio.run(build_section_store())
    elif cmd == "section":
        asyncio.run(run_section())
    elif cmd == "score":
        report()
    else:
        print("usage: claim_arm.py [test|build|oracle|dump|score]")
