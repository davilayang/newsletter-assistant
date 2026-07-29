# verification — open questions

The decisions still in flight for the grounding-verification subsystem. Each is
phrased as a question, a current lean, and what would resolve it. Settled design
lives in [`README.md`](README.md); this file is the working edge.

## Q1 — Verifier architecture: how does a judge align a claim to its cited units, and on what verdict scale?

Before an LLM judge is trusted to score `answer_precision` at scale (README §
"Offline"), two axes need pinning:

- **Alignment** — given a claim and the source units it cites, what exactly does
  the judge compare? Options span "claim vs only its cited units" (tight, but
  blind to a claim that's true elsewhere in the source and just mis-cited) through
  "claim vs the whole source" (catches that, but costlier and looser).
- **Verdict scale** — binary (grounded / not) vs a ternary that separates a
  legitimate hedge from an outright reject (e.g. **ground / hedge / reject**),
  which matches how faithfulness actually degrades (overstatement is not the same
  failure as fabrication).

**Current lean:** an align×verdict ablation grid decides it empirically rather than
by argument — run the candidate combinations against a human-labelled gold and
keep the one whose verdicts best match human judgement. **Resolved by:** the
grader-vs-human calibration harness in
`packages/eval/src/eval/grader_validation/`.

## Q2 — Gold set: does the labelled set actually support the precision claim?

A precision score is only as trustworthy as the gold it was calibrated on. The
gold has to cover the hard cases (miscited-but-plausible, stripped hedges,
manufactured "yes" on a source that says "no"), be labelled to a frozen contract,
and be in-distribution with real production questions.

**Status:** an initial claim-level gold has been built (ternary labels; a leap
taxonomy distinguishing kinds of unsupported jump). **Open:** whether its coverage
and label reliability are sufficient to certify a judge, or whether it needs
expansion on the adversarial cases. **Resolved by:** an inter-labeller / verifier
agreement pass against it.

## Q3 — Should any precision signal ever become a live gate, or stay observe-only?

Today the tool is observe-only: it speaks whatever it generates and posts scores
after the fact. A future option is to *gate* — have the tool hedge or refuse when
an in-line verifier flags an ungrounded claim before it's spoken.

**Current lean:** if a gate is added, split it — a **safety-hard** floor that only
blocks the clear-fabrication case, kept separate from a **quality report** that
observes the softer degradations. A single strict gate on a not-yet-reliable judge
would suppress good answers (the false-positive cost is a refused-but-correct
answer spoken as "I don't see that"). **Resolved by:** Q1/Q2 landing first — no
live gate on an uncalibrated judge.

## Q4 — Derived / synthesis claims: how do you verify a claim the source doesn't state verbatim?

The hardest case. A useful answer often *synthesises* — combines two source facts
into a conclusion the source never states in one place. That is legitimate, not a
fabrication, but it can't be verified by matching the claim to a single cited unit.
The failure to guard against is the **plausible leap**: a synthesis that sounds
reasonable but the source doesn't actually license.

**Status:** design-level only. The shape under consideration is a claim-level
verifier that classifies a derived claim as legitimate-synthesis vs unsupported-leap,
against a taxonomy of leap types, scored on a paired grid that trades recall against
citation leakage. **Resolved by:** a dedicated derived-claim evaluation, not yet run.
This is downstream of Q1–Q3.
