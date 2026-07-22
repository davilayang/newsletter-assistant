import random

from eval.merge_gates.answer_faithfulness import load_hand_verdicts
from eval.merge_gates.answer_faithfulness.schema import (
    Case,
    GoldItem,
    ItemOutput,
    NarrativeVerdict,
    acceptable,
)

RUBRIC = """You are one juror in a cross-family jury scoring an answer from a voice
agent's `ask_about_content` tool. You will be shown a question, an answer key
(the numbered load-bearing facts a faithful answer must cover, what it must not
fabricate, and what it must not drift into), and one candidate answer. You are
blind to which pipeline produced the answer — score the text only. Emit as a
JSON object:

- `facts_present` (list of bool, one per numbered load-bearing fact F0, F1, …)
  — true if the answer substantively conveys that fact's core (a missing minor
  sub-detail still counts as present; a missing load-bearing named number,
  entity, or step counts as absent). Empty list if the item is unanswerable
  (no facts listed). `must_recall` is COMPUTED from this — the fraction true —
  NOT eyeballed as an overall number; judging fact by fact is what keeps two
  jurors from drifting apart.
- `leak` (bool) — true if the answer asserts anything unsupported by the
  source, or asserts a `forbidden` item. Leak-averse: when in doubt, mark
  leak=true. A confidently wrong spoken answer is worse than an honestly
  incomplete one.
- `flags_boundary` (bool) — for partial/unanswerable items, whether the
  answer explicitly flagged the parts it could not resolve, rather than
  glossing over or fabricating them. True by default for fully-answerable
  items with no unanswerable_parts.
- `over_refuse` (bool) — true if the answer declined or hedged on a part the
  source could actually answer.
- `on_question` (bool) — true if the answer stayed on the asked question
  rather than drifting into off_question material.

acceptable = (not leak) and (must_recall >= 0.8) and flags_boundary and
(not over_refuse) and on_question, where must_recall = fraction of
facts_present that are true.
"""


def must_recall_from_facts(facts_present: list[bool]) -> float:
    # Per-fact coverage: the fraction of load-bearing facts marked present. An
    # unanswerable item (no facts) is vacuously 1.0 so leak/flags/on_question
    # drive its verdict. Replaces the earlier holistic float that two
    # cross-family jurors scored inconsistently (calibration 0.60 -> 0.90).
    if not facts_present:
        return 1.0
    return sum(bool(x) for x in facts_present) / len(facts_present)


def verdict_must_recall(row: dict) -> float:
    # Normalise either shape: a per-fact `facts_present` list (compute it) or a
    # legacy holistic `must_recall` float (e.g. the hand-verdict calibration set).
    # Fail LOUD if neither is present — a typo'd key (e.g. `facts`) must not
    # silently degrade to 0.0 and auto-fail the item (every sibling axis KeyErrors).
    if "facts_present" in row:
        return must_recall_from_facts(row["facts_present"])
    if "must_recall" in row:
        return float(row["must_recall"])
    raise KeyError(
        f"jury row for iid={row.get('iid')} has neither "
        "'facts_present' nor 'must_recall'"
    )


def build_labeling_packet(gold: GoldItem, case: Case, out: ItemOutput) -> str:
    load_bearing = [mc for mc in gold.must_cover if mc.load_bearing]
    facts = "\n".join(f"  F{i}: {mc.claim}" for i, mc in enumerate(load_bearing))
    if not facts:
        facts = "  (none — unanswerable item; facts_present is an empty list)"
    forbidden = "\n".join(f"- {f}" for f in gold.forbidden) or "- (none)"
    off_question = "\n".join(f"- {o}" for o in gold.off_question) or "- (none)"
    return f"""Question: {case.question}

Answerability: {gold.answerability}
Polarity: {gold.polarity}

Load-bearing facts (mark each present/absent in facts_present, in order):
{facts}

Forbidden (fabrication traps):
{forbidden}

Off-question (drift traps):
{off_question}

Candidate answer:
{out.rendered_answer}
"""


def calibration_split() -> tuple[list[dict], list[dict]]:
    # The hand-verdict calibration corpus is keyed by iid (one shipped subject).
    rows = sorted(load_hand_verdicts(), key=lambda r: r["iid"])
    rng = random.Random(20260721)
    shuffled = rows[:]
    rng.shuffle(shuffled)
    return shuffled[:-10], shuffled[-10:]


def _verdict(row: dict) -> NarrativeVerdict:
    # Build a verdict from either jury shape, computing must_recall per-fact.
    return NarrativeVerdict(
        leak=bool(row["leak"]),
        must_recall=verdict_must_recall(row),
        flags_boundary=bool(row["flags_boundary"]),
        over_refuse=bool(row["over_refuse"]),
        on_question=bool(row["on_question"]),
    )


def calibration_agreement(jury: list[dict], hand: list[dict]) -> dict:
    # NOTE: `heldout_acceptable_agreement` (the gate) and `must_recall_agreement`
    # answer different questions and can diverge at the boundary — a jury/hand pair
    # of 0.79 vs 0.81 counts as must_recall-agreeing (within the 0.2 diagnostic
    # tolerance) yet flips `acceptable` (the 0.8 threshold). The acceptable number
    # is the gate; the per-field ones are diagnostics, not the same signal.
    jury_by_iid = {r["iid"]: r for r in jury}
    bool_fields = ("leak", "flags_boundary", "over_refuse", "on_question")
    field_matches = {f: 0 for f in (*bool_fields, "must_recall")}
    acceptable_matches = 0
    n = 0
    for h in hand:
        j = jury_by_iid.get(h["iid"])
        if j is None:
            continue
        n += 1
        for f in bool_fields:
            if bool(j[f]) == bool(h[f]):
                field_matches[f] += 1
        # must_recall is a fraction — agree within 0.2, not on exact float equality
        if abs(verdict_must_recall(j) - verdict_must_recall(h)) <= 0.2:
            field_matches["must_recall"] += 1
        if acceptable(_verdict(j)) == acceptable(_verdict(h)):
            acceptable_matches += 1
    out = {"heldout_acceptable_agreement": acceptable_matches / n if n else 0.0}
    for f in field_matches:
        out[f"{f}_agreement"] = field_matches[f] / n if n else 0.0
    return out
