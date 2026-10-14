# Evaluations of the implemented approaches

Each verification approach, the eval that judged it, the result, and what shipped.
Scope is `ask_about_content` (see [`README.md`](README.md)); harnesses live under
`packages/eval/src/eval/`; the decisions these drove are in [`decisions.md`](decisions.md).

The arc — how the evals build on each other:

```
E0 refuse from outside the source        the founding verifier
      ▼
E1 citation contract (index, not quote)  what a statement points at
      ▼
E2 answer architecture ─ E3 answer shape (statements-first)   ⇒ grounding by construction
      ▼
E6 faithfulness gold ─ E7 derived-statement entail (vs raw source) ─ E8 lever = primitive calibration
      ▼
E10 judge calibration (sonnet-5: κ 0.716 / leak-recall 0.94)   ⇒ SHIPPED post-session score

supporting methodology:  E4 faithfulness floor · E5 structural live signal · E9 replay workbench
```

## E0 — Founding guardrail: refuse from outside the source (0.28.5, 2026-05-29)

**Verdict:** the refusal *is* the real verifier — an A/B caught the prior prompt
fabricating a NeurIPS paper with invented quotes; teaching the sub-agent to say "I
don't see that in the content" is the origin of every later grounding guarantee.

The behaviour: the sub-agent returns a verbatim "I don't see that in the content"
for out-of-source questions — the refusal statements-first still enforces today. (The
fabricated NeurIPS paper the prior prompt produced was on questions the transcript
never addressed.)

## E1 — Citation contract: index-pointer vs verbatim-quote (2026-07-12)

**Question:** how should a statement reference the source — an index pointer into
numbered units, or a verbatim quote matched back to the text?

**Method:** an A/B/C bake-off on real prod content — (A) verbatim quote + exact
match, (B) verbatim quote + `difflib` fuzzy, (C) index pointer.

**Result:** **C (index pointer) won.** Verbatim contracts are fabrication-prone and
fail on transcripts (~0 newlines → also drove the sentence-split + fixed-window
chunker over line/paragraph splitting). Load-bearing side result: on the
~90%-conceptual question distribution only **~40% of statements carry a checkable
token**, and the lexical check added **0 extra catch over the empty-statements
refusal** (planted-unanswerable: 5/5 refused by the refusal alone) — i.e. the
refusal is the real verifier, lexical is opportunistic.

## E2 — Answer architecture: constrained single call vs 3-call pipeline

**Question:** single constrained call (statements + projected answer) or a 3-call
"recall-max" pipeline?

**Method:** an answer-quality gold of **73 real production questions**,
cross-family jury-labelled, **leak-averse 4:1** (a fabricated "yes" penalised 4x a
missed detail — precision over recall, correct for a trust surface).

**Result:** the **single constrained call won at every model tier**; the 3-call
pipeline **fabricated 5–7x more** by manufacturing a "yes" where the source says
"no". Model choice dominated arm choice.

**Shipped (2026-07-20, reversing the earlier ship-3-call bet):** the constrained
single call. **The live model remains `gpt-4.1-mini`** (config/models.yaml); the
eval *recommended* a `gpt-5`-family upgrade, but that is a **separate follow-up PR,
not yet shipped** — do not describe gpt-5 as live.

## E3 — Answer shape: statements-first vs answer-first

**Result / rationale:** statements-first won — strict schema decoding generates fields
in declaration order, so `statements` first forces source-pointed statements *before* the
spoken reply ("grounding by construction"). The earlier free-narrative shape also
bled `[i]` markers into speech on ~40% of E2's answers; statements-first + the
projection prompt removes that. **Shipped 2026-07-21.**

## E4 — `answer_faithfulness`: a decision race, then a floor

**Verdict:** started as an active narrative-vs-statements-first race, collapsed to a
single-subject regression floor once statements-first shipped; the lesson that stuck is
per-fact `must_cover` marking (juror agreement 0.90) beat holistic-float scoring
(0.60) — and a coverage floor structurally can't catch fabrication (why E6 exists).

**Specifics:** a 31-item paired-McNemar A/B (narrative-first vs statements-first,
shipped 0.46.13) that collapsed to a single-subject regression floor at 0.46.15
once statements-first shipped. The retired holistic-float `must_recall` scoring was
unreproducible across two cross-family jurors (0.60); per-fact `must_cover` marking
replaced it (0.90).

## E5 — Structural stats as the live regression signal (observe-only)

**Verdict:** cheap deterministic checks are the only always-on live signal, but
they see structure (uncited / dangling / marker-leak), never truth; the
precision-first cut kept uncited/dangling live and pushed the length-confounded
recall proxies offline.

Structural tripwires cover F3/F4/F8/F14. The **2026-07-25 precision-first
decision** sharpens the live board to **precision-only**: drop `answer_coverage`
(a length-confounded recall proxy → kp's offline eval) and `answer_statement_count`
(informational), keep uncited/dangling. Rationale: "recall miss = missed
opportunity, self-correcting; precision failure = false memory, silently
corrupting." **As shipped (E10):** uncited/dangling folded into one
`answer_structural_integrity` score, and the semantic `leak_rate` landed as the
**per-session** trust headline (`evidence_grounded`) — the earlier plan pencilled it offline;
the calibrated judge made a per-session score affordable. Live registry:
`packages/eval/src/eval/session_scores/SCORE_LEDGER.md`.

## E6 — Statement-level faithfulness gold (offline, semantic) — in progress

**Verdict:** the offline gold that must exist before any semantic judge is trusted
— design settled (blind two-layer, frozen ternary label, staged N, cross-family
judge governance); it's the substrate the pending verifier-method decisions depend
on.

The gold a semantic judge (Approach 3) must be calibrated against before it can
score `answer_precision` at scale
(`packages/eval/src/eval/grader_validation/statement_faithfulness/`). Design settled:
**blind two-layer** (Layer-1 answer key authored seeing only article+question,
never any arm's answer; Layer-2 per-arm jury); **ternary label
(ground/hedge/reject) frozen**; staged N (pilot 12–15 → screen ~100 → power ~240);
**judge governance** — primary judge is cross-family to the SUT (avoids same-family
self-preference, 2410.21819), a secondary model used only for coverage/on-question
(not faithfulness), human audit of 100% of leak + negative-polarity probes (κ=0.77).
Standing: substrate for the **pending** verifier-method decisions in `decisions.md`.

## E7 — Frozen-statement arm race: how to verify a derived statement (2026-07-17)

**Question:** for inferential-derivable statements, what does the verifier entail
against?

**Method:** a 25-item derived-statement gold, three arms — (A) entail each statement
against the raw source lines; (B) entail against kp's atomic claim store; (C)
decompose + a composition-license gate.

**Result:** **A won 13/15, 0 leak, 0 over-refusal.** **B failed on extraction
quality** (over-refuses when kp's extraction dropped a supporting claim). **C
earned nothing** — its motivating hypothesis (whole-statement entailment waves
compositional leaps through) *did not hold*, because A already rejects leaps at the
core-entail step; C added a leak + instability. Verdict: verify-against-raw-source
is the validated derived-statement strategy; the composition gate and kp-claim-store
variant are rejected.

## E8 — 2×2 fix screen: the real lever is primitive calibration (2026-07-17)

**Method:** raced binary→3-way entailment × splitter-v1→v2 on Arm A.

**Result:** **neither is a clean win**; the both-fixes arm was *worst* (17/25 vs
incumbent 20/25). Root cause: every arm sits downstream of **one uncalibrated
`entail` primitive wrong in both directions at once** (negation-lenient → misses
contradictions; over-strict on bundled cores → over-refuses partials). Verdict:
**"the lever is primitive calibration, not verify architecture."** Also flagged a
mis-built gold cell (all 5 contradiction items put the contradiction in the statement
*core*; the subtle contradicted-*extension* case had n=1). This is why the
align×verdict pending decision carries a primitive-calibration caveat.

## E9 — Verifier replay workbench (methodology, 0.46.5)

**Verdict:** a no-LLM, no-cost replay of production `sessions.db` calls that shows
exactly which real-prod outcomes a `grounding.py` change flips per statement — the
cheap way verifier changes were validated against production (the `agent_session`
fixtures can't, they mock at the tool boundary so the real verifier never runs).

The notebook `dump_verify__session.ipynb` re-runs the production
verify/classify/render logic over recorded `sessions.db` LLM calls to produce the
per-statement flip report.

## E10 — Judge calibration: does a cheap cross-family judge match the gold? (2026-07-30)

**Question:** can an off-the-shelf judge reproduce the 100-statement human gold's
ternary verdicts well enough to post as a per-session trust score — and which
model?

**Method:** the single verdict primitive — `entail(statement, raw_source) →
{ground/hedge/reject}` — run over all 100 `screen_gold` statements, **reusing the exact
labeling packet + leak-averse rubric the gold was adjudicated under** (so
disagreement reflects the judge, not a rubric mismatch). Scored judge-vs-gold on
**Cohen's κ**, **leak-recall** (recall on gold-`reject` — the fabrications), and
the full confusion matrix. Harness: `grader_validation/statement_faithfulness/`
(`judge.py` + `calibrate.py`, cross-family Anthropic judge via `langchain-anthropic`,
isolated from the ChatOpenAI-only `core.llm` until this gate passed).

**Result:** the cheap judge **failed**, the escalated one **passed** — and it was
the *model*, not the architecture, that moved the number (confirming E8's "lever
is primitive calibration"):

| Judge | ternary κ | binary κ (reject-vs-rest) | leak-recall | fabrications waved through as fact |
|---|---|---|---|---|
| Haiku | 0.38 | — | 0.44 (7/16) | 3 |
| **Sonnet-5** | **0.53–0.59** | **0.716** | **0.94 (15/16)** | **0** |

**Why the ternary κ understates the judge — and why binary κ is the number that
governs the accept.** The trust score only penalises `reject` (fabrication);
`ground` vs `hedge` (fair-synthesis vs overstatement) is a genuinely fuzzy call
the score never acts on. The *ternary* κ mixes agreement on all three labels, so
it is dragged down by that fuzzy boundary — and it is noisy run-to-run (0.59 on
the first run, 0.526 on the 2026-08-02 re-run; the judge samples without a pinned
temperature) and mechanically deflated by 68 % `ground` prevalence (the kappa
paradox). Collapsing to **binary κ = reject-vs-rest (0.716, "substantial")**
measures exactly the boundary the score uses, and it clears the bar cleanly.
The 2026-08-02 confusion matrix (gold\\judge): `ground`=[51,12,5], `hedge`=[5,8,3],
`reject`=[0,1,15] — the one missed fabrication was labelled `hedge` (still flagged,
not waved through), and the 5 `ground→reject` cells are over-rejection in the
*safe* direction, so the metric reads slightly pessimistic rather than falsely
reassuring. Calibration harness: `grader_validation/statement_faithfulness/calibrate.py`
(now also emits binary κ). Full run logged to the Notion **Knowledge OS — Eval
Runs** DB (`answer-verification`, 2026-07-30):
[judge-agreement 0.716](https://app.notion.com/3b1d130d613181a79250cff80a1d465c) ·
[leak-recall 0.94](https://app.notion.com/3b1d130d613181e4b926e7bc638e6e73) ·
[fabrication_rate 0](https://app.notion.com/3b1d130d61318110b48ee846a9606f30).

**Decided (2026-07-30, confirmed 2026-08-02):** judge = `claude-sonnet-5`; the
4-stage chain stays dissolved (single primitive); delivery = a post-session score.
κ 0.59/0.526 ternary accepted **because binary κ (0.716) + leak-recall (0.94) are
what matter for a precision-first trust signal** — not gate-moving. **Production
wiring landed** (judge in `core.verification`; per-session emission from a detached
process started by `evaluators/run.py::spawn_answer_verification`; until 2026-10-14 it was a daemon
thread the worker killed on exit, so no judge score reached production Langfuse between 2026-08-01 and that date). It first posted three flat
`answer_*` scores; from 2026-08-11 it posts the `evidence_grounded` holder plus the
observe-layer `answer_structural_integrity`, with judged-coverage demoted from a score to
the suppression input behind the holder.

## Designed but not yet run

- **`spoken_faithful` calibration gold** — the `prose → statements` check (the main
  agent's spoken rephrasing vs the `ask_about_content` statements + extraction narrative it
  drew on) shipped 2026-08-10 as an observe-only score with **no human gold and
  no calibration run yet** — E10's methodology (blind gold, cross-family judge,
  κ + leak-recall) has not been repeated for this judge. Read `spoken_faithful`
  as a trend, not a trust number, until this lands. Not yet started.
- **Decontextualization A/B/C** — pre-registered arms (raw-only / premise-only /
  retrieve-premise+verify-raw), metrics false-neg / false-pos / recall@k, reuses
  E9's workbench; kill signal C≈A.
- **Offline cross-provider checker-ensemble leak-miner** — re-check already-spoken
  prod answers with an OpenAI + an Anthropic checker, four-bucket verdict to
  separate statement-extraction variance from grader agreement; a map-reduce over long
  source for the "lost in the middle" case (the pilot's one real leak sat at source
  line 72 of 232). Planned; likely superseded by grounding-by-construction.

## How this file is maintained

Headline eval numbers (a κ, a leak-recall, a decision figure that picked an arm or
cleared a gate) are the record-of-record in the Notion **"Knowledge OS — Eval
Runs"** database (data-source `38fd130d-6131-8064-bc5a-000b445a05ff`) — one row per
`(Benchmark, Metric, Value)` with N, Model, Code rev, Run date, and self-contained
Notes. This file is a **curated narrative projection** of the evals that matter for
the verification story, **not** a 1:1 ledger — E0–E10 mix shipped-eval writeups,
in-progress work, and synthesis findings, and not every one has a logged Notion
row (E10's judge-calibration run does). When a headline result lands, log it to
the DB first (surface-then-confirm), then fold the narrative in here.
