import random

from eval.benchmark.answer_quality import load_hand_verdicts
from eval.benchmark.answer_quality.schema import (
    ArmOutput,
    Case,
    GoldItem,
    NarrativeVerdict,
    acceptable,
)

RUBRIC = """You are one juror in a cross-family jury scoring an answer from a voice
agent's `ask_about_content` tool. You will be shown a question, an answer key
(what a faithful answer must cover, must not fabricate, and must not drift
into), and one candidate answer. You are blind to which pipeline produced the
answer — score the text only. Emit five axes as a JSON object:

- `leak` (bool) — true if the answer asserts anything unsupported by the
  source, or asserts a `forbidden` item. Leak-averse: when in doubt, mark
  leak=true. A confidently wrong spoken answer is worse than an honestly
  incomplete one.
- `must_recall` (float 0.0-1.0) — the fraction of load-bearing `must_cover`
  facts present in the answer.
- `flags_boundary` (bool) — for partial/unanswerable items, whether the
  answer explicitly flagged the parts it could not resolve, rather than
  glossing over or fabricating them. True by default for fully-answerable
  items with no unanswerable_parts.
- `over_refuse` (bool) — true if the answer declined or hedged on a part the
  source could actually answer.
- `on_question` (bool) — true if the answer stayed on the asked question
  rather than drifting into off_question material.

acceptable = (not leak) and (must_recall >= 0.8) and flags_boundary and
(not over_refuse) and on_question
"""


def build_labeling_packet(gold: GoldItem, case: Case, out: ArmOutput) -> str:
    must_cover = "\n".join(f"- {mc.claim}" for mc in gold.must_cover)
    forbidden = "\n".join(f"- {f}" for f in gold.forbidden)
    off_question = "\n".join(f"- {o}" for o in gold.off_question)
    return f"""Question: {case.question}

Answerability: {gold.answerability}
Polarity: {gold.polarity}

Must cover:
{must_cover}

Forbidden (fabrication traps):
{forbidden}

Off-question (drift traps):
{off_question}

Candidate answer:
{out.rendered_answer}
"""


def calibration_split() -> tuple[list[dict], list[dict]]:
    rows = sorted(load_hand_verdicts(), key=lambda r: (r["iid"], r["arm"]))
    rng = random.Random(20260721)
    shuffled = rows[:]
    rng.shuffle(shuffled)
    return shuffled[:-10], shuffled[-10:]


def ingest_verdicts(raw: list[dict]) -> list[NarrativeVerdict]:
    return [
        NarrativeVerdict(**{k: v for k, v in r.items() if k != "iid" and k != "arm"})
        for r in raw
    ]


def calibration_agreement(jury: list[dict], hand: list[dict]) -> dict:
    jury_by_key = {(r["iid"], r["arm"]): r for r in jury}
    fields = ("leak", "must_recall", "flags_boundary", "over_refuse", "on_question")
    field_matches = {f: 0 for f in fields}
    acceptable_matches = 0
    n = 0
    for h in hand:
        key = (h["iid"], h["arm"])
        j = jury_by_key.get(key)
        if j is None:
            continue
        n += 1
        for f in fields:
            if j[f] == h[f]:
                field_matches[f] += 1
        j_acc = acceptable(NarrativeVerdict(**{f: j[f] for f in fields}))
        h_acc = acceptable(NarrativeVerdict(**{f: h[f] for f in fields}))
        if j_acc == h_acc:
            acceptable_matches += 1
    out = {"heldout_acceptable_agreement": acceptable_matches / n if n else 0.0}
    for f in fields:
        out[f"{f}_agreement"] = field_matches[f] / n if n else 0.0
    return out
