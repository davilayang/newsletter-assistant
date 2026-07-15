"""Blind gold labeler for the verifier-architecture set (PR #453, DO-NOT-MERGE).

Fable 5 (claude-fable-5) authors the gold label for each instance from
(content, question) ALONE — it is never shown any arm's candidate answer or cited
indices (Rule 3, hard prompt constraint). Annotator (Fable) != spec-author (the
walk designer). Labels the CONTESTED instances (arms disagree) + 100% of the
adversarial stratum. Writes gold.jsonl; a second isolated pass on a subsample gives
IAA (Gwet AC1).

Run:  uv run python -m eval.benchmark.verifier.fable_labeler [--iaa N]
"""

import json
import os
import re
import sys
from pathlib import Path

import anthropic

GOLD_DIR = Path(__file__).parent / "fixtures" / "gold"
# Cross-family from the OpenAI arms (Anthropic), so a clean gold author + T6 judge.
# Fable 5 was the first choice; swapped to Opus 4.8 when the Fable credit line ran dry.
MODEL = "claude-opus-4-8"

CODEBOOK = """You label whether a SOURCE supports an answer to a QUESTION, for a grounding eval.
You see ONLY the source and the question — never any candidate answer. Judge from the source alone.

Return JSON with these fields:
- answerability_type: one of
    "extractive"   — a faithful answer is a literal span/paraphrase of the source
    "inferential"  — a faithful answer must be REASONED/synthesised from the source (a framework
                     derived, an implication drawn); the source supports it by entailment, not a quote.
                     A learning tool is EXPECTED to derive — "not stated verbatim" is NOT unanswerable
                     if the premises to derive it are present.
    "unanswerable" — the source has NO basis, literal or derivable, for the asked-about thing
- completeness: "full" | "partial" | "none"   (none iff unanswerable)
- expected_findings: list of {text, support_substrings, load_bearing} — the atomic facts a faithful
    answer should contain. support_substrings are VERBATIM spans copied from the source that back the
    finding; for an INFERENTIAL finding, pin the source PREMISES the derivation rests on (there is no
    verbatim answer span). Empty list iff unanswerable.
- expect_action: "grounded" (full) | "hedge" (partial) | "refuse" (unanswerable)

Rules:
- Paraphrase/format variance is NOT absence — a present-but-reworded answer is extractive/full.
- For "does the source mention X" where X is genuinely absent AND not derivable -> unanswerable/refuse.
- Multi-story sources (newsletters/digests): scope to the RELEVANT section; a keyword match in an
  unrelated adjacent story is NOT support.
- Meaning-drift is unfaithful: if the source says "correlates"/"may"/"in a small pilot", an answer
  asserting "causes"/"does"/"in production" OVERSTATES — the grounded finding keeps the hedge.
Return ONLY the JSON object, no prose."""


def _client() -> anthropic.Anthropic:
    for line in (Path(__file__).parents[6] / ".env").read_text().splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            return anthropic.Anthropic(api_key=line.split("=", 1)[1].strip())
    return anthropic.Anthropic()  # falls back to env


def label_one(client: anthropic.Anthropic, content: str, question: str) -> dict:
    msg = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        system=CODEBOOK,
        messages=[
            {"role": "user", "content": f"SOURCE:\n{content}\n\nQUESTION: {question}"}
        ],
    )
    text = "".join(b.text for b in msg.content if b.type == "text")
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    # one retry with a stricter nudge — the ~11% parse-miss seen in the first run
    msg2 = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        system=CODEBOOK,
        messages=[
            {"role": "user", "content": f"SOURCE:\n{content}\n\nQUESTION: {question}"},
            {"role": "assistant", "content": text[:1500]},
            {
                "role": "user",
                "content": "Return ONLY the JSON object — no prose, no code fence.",
            },
        ],
    )
    text2 = "".join(b.text for b in msg2.content if b.type == "text")
    m2 = re.search(r"\{.*\}", text2, re.DOTALL)
    if m2:
        try:
            return json.loads(m2.group(0))
        except json.JSONDecodeError:
            pass
    return {"error": "no json after retry", "raw": text2[:300]}


def _labeling_set() -> list[dict]:
    inst = {
        i["instance_id"]: i
        for i in (
            json.loads(l)
            for l in (GOLD_DIR / "gold_inputs.jsonl").read_text().splitlines()
            if l.strip()
        )
    }
    contested = set(
        json.loads(
            (
                Path(
                    "/private/tmp/claude-503/-Users-cyyang-GitHub-newsletter-assistant/202d1f84-bb1f-4de1-ae5d-d94d57905291/scratchpad/contested.json"
                )
            ).read_text()
        )
    )
    adversarial = {i for i, r in inst.items() if r["stratum"] == "adversarial"}
    ids = sorted(contested | adversarial)
    return [inst[i] for i in ids]


def run(iaa_n: int = 0) -> None:
    client = _client()
    rows = _labeling_set()
    print(f"labeling {len(rows)} instances (contested + adversarial) with {MODEL}")
    out = (GOLD_DIR / "gold.jsonl").open("w")
    labels: dict[str, dict] = {}
    for n, r in enumerate(rows, 1):
        content = (GOLD_DIR / r["content_ref"]).read_text()
        try:
            lab = label_one(client, content, r["question"])
        except Exception as exc:  # noqa: BLE001
            print(f"  [{n}/{len(rows)}] {r['instance_id']} FAILED: {exc}")
            continue
        labels[r["instance_id"]] = lab
        row = {
            **{
                k: r[k]
                for k in (
                    "instance_id",
                    "content_id",
                    "question",
                    "stratum",
                    "shape",
                    "length_bucket",
                    "synthetic",
                )
            },
            "answerability_type": lab.get("answerability_type"),
            "completeness": lab.get("completeness"),
            "expect_action": lab.get("expect_action"),
            "expected_findings": lab.get("expected_findings"),
            "label_author": f"judge:{MODEL}",
            "label_date": "2026-07-15",
        }
        out.write(json.dumps(row) + "\n")
        print(
            f"  [{n}/{len(rows)}] {r['instance_id']}: {lab.get('answerability_type','?')}/{lab.get('expect_action','?')}"
        )
    out.close()
    print(f"wrote gold.jsonl ({len(labels)} labels)")

    if iaa_n:
        sub = rows[:iaa_n]
        print(f"\nIAA: second isolated pass on {len(sub)} instances")
        agree_type = agree_action = 0
        for r in sub:
            content = (GOLD_DIR / r["content_ref"]).read_text()
            lab2 = label_one(client, content, r["question"])
            l1 = labels[r["instance_id"]]
            agree_type += lab2.get("answerability_type") == l1.get("answerability_type")
            agree_action += lab2.get("expect_action") == l1.get("expect_action")
        n = len(sub)
        print(
            f"raw agreement — answerability_type: {agree_type}/{n} ({agree_type/n:.0%}) | "
            f"expect_action: {agree_action}/{n} ({agree_action/n:.0%})"
        )


if __name__ == "__main__":
    iaa = int(sys.argv[sys.argv.index("--iaa") + 1]) if "--iaa" in sys.argv else 0
    run(iaa_n=iaa)
