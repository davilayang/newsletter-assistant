# Evaluations of the implemented approaches

Each implemented verification approach, the eval that validated it, the result,
and what shipped as a consequence. Scope is the `ask_about_content` drill-down
tool (see [`README.md`](README.md)). The harnesses live under
`packages/eval/src/eval/`; the decisions these evals drove are in
[`decisions.md`](decisions.md).

## E1 — Answer architecture: constrained single call vs 3-call pipeline

**Question:** does a single constrained LLM call (claims + projected answer in one
shot) or a 3-call "recall-max" pipeline produce more faithful drill-down answers?

**Method:** an answer-quality gold of **73 real production questions**,
cross-family jury-labelled, with a **leak-averse 4:1** weighting (a fabricated
"yes" penalised 4x a missed detail — precision valued over recall, correct for a
trust surface).

**Result:** the **single constrained call won at every model tier.** The 3-call
pipeline **fabricated 5–7x more** by manufacturing a "yes" on questions the source
answers with "no" — it bought recall at the cost of precision. The model choice
dominated the arm choice (a stronger model helped more than the pipeline shape).

**Shipped (2026-07-20, reversing the earlier ship-3-call bet):** the constrained
single call, with a model upgrade toward the `gpt-5` family. This is the
`ContentAnswer` single-call design in `approaches.md`.

## E2 — Answer shape: claims-first vs answer-first

**Question:** should the schema emit the spoken answer first (and cite it after)
or the claims first (and project the answer from them)?

**Result / rationale:** claims-first won — under strict schema decoding the model
generates fields in declaration order, so declaring `claims` first forces it to
commit source-pointed claims **before** writing the spoken reply. The reply
becomes a projection of already-cited claims rather than a free paragraph that
citations are bolted onto — "grounding by construction." The earlier free-narrative
(answer-first-ish) shape also bled `[i]` citation markers into speech on ~40% of
answers on the E1 gold; claims-first plus the projection prompt removes that.

**Shipped (2026-07-21):** the claims-first `ContentAnswer` field order.

## E3 — Deterministic structural stats as the live regression signal

**What runs:** over every `ask_about_content` answer, code computes structural
stats — uncited-claim rate, dangling-citation rate (index out of the source's
unit range), coverage, claim count — with **no LLM judge**. These post per session
to Langfuse as observe-only signals (the tool never gates in production, per the
2026-07-20 observe-only decision).

**Standing:** these are the cheap, always-on regression tripwires for the
*structural* failures (F3 / F4 / F8 / F14 in `approaches.md`) — they catch a
prompt/schema regression that breaks the citation structure, but by design cannot
see semantic faithfulness. The current redesign folds uncited + dangling into a
single `answer_groundedness` watch, keeps a `answer_marker_leak` gate, and demotes
coverage/claim-count; the live-registry state is cataloged in
`packages/eval/src/eval/session_scores/SCORE_LEDGER.md`.

## E4 — Grounding-verifier baseline (offline, observe-only)

**What it is:** an offline baseline harness for the `ask_about_content`
grounding-verifier lexical check, under
`packages/eval/src/eval/grader_validation/verifier/`. It reports precision / recall
for the check against a fixture corpus. Nothing live gates on it —
`ask_about_content` is observe-only — so this is a calibration/measurement harness,
not a release gate.

**Why it exists:** to measure whether a cheap lexical grounding check is trustworthy
before anything depends on it. Part of the evidence that the lexical `verify_*`
approach was too shallow to gate on (see the rejected-approaches list in
`approaches.md`).

## E5 — Claim-level faithfulness gold (offline, semantic)

**What it is:** a claim-level fabrication/overstatement gold for `ask_about_content`
under `packages/eval/src/eval/grader_validation/claim_faithfulness/` — the gold
that a semantic judge (Approach 3) must be calibrated against before it can score
`answer_precision` at scale.

**Standing:** this is the substrate for the **pending** verifier-method decisions
in `decisions.md` (alignment, verdict scale, judge-vs-human agreement). The method
itself is not yet finalised — this file will record its results once the
align×verdict calibration lands.

## E6 — Card-ablation (verification-adjacent)

**Question:** does injecting the prepared Topic Card as a per-turn system message
help or hurt grounded answering?

**Result:** it **hurt** — the system-role card structurally out-ranks the
tool-role source and *suppresses* verified `ask_about_content` retrieval (an
authority inversion: the agent answers from the terse card instead of drilling
into the source).

**Shipped (2026-07-19):** drop the per-turn Topic Card injection by default; the
card is a *lead toward* verified retrieval, not an answer bank (2026-07-18). This
protects the grounded path rather than the answer content itself, which is why it
sits here as verification-adjacent.
