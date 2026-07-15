# Verifier-architecture gold eval — pre-registration

**Locked before any arm runs.** Edits after results land are a red flag: bump `label_date`
and note what changed rather than silently rewriting.

This gold set makes **one decision**. It is *not* the release gate for the currently-shipped
verifier — that is `../verifier_golden.yaml` (`poe test-verifier`), which asks "is the
current verifier safe to enable." This set asks: **which verifier method should we build.**

## The decision (isolated)

> Which **align × verify** method for the `ask_about_content` grounding verifier gives the
> best fabrication-leak ↔ over-refusal tradeoff — best-possible, offline paradigms included.

**Regime-scoped, not global.** The decision is scoped to this product's actual use: **conceptual
questions over single-topic long-form learning material.** Evidence: of 107 real production
questions, **0 asked for a specific value** — 60 explicitly conceptual ("how does X work", "what
does Y mean"), 47 conceptual-implicit ("list all use cases", "does it mention X"). The product
is a *learning tool* (new-idea absorption), not a fact-retrieval tool. The winner is "best for
this regime"; a global-verifier claim is deliberately out of scope (and unneeded — the product
IS this regime). This scope is load-bearing: it demotes two arms (see below) whose triggering
cells are out-of-distribution here.

The winner is chosen on **accuracy AND latency jointly**, not max-accuracy: cost + latency
are recorded per instance and a latency ceiling is pre-registered alongside correctness.

**Frozen (held constant across all arms — scope declarations, not tested here):**
- **Decompose** — verify-leaf / speak-parent + decontextualization, at the intended
  production pattern. The arm ordering is *conditional on this decompose quality*; a
  materially better decompose (settled by its own separate eval) means re-running the arms
  against the new frozen decompose (cheap — gold is immutable). Decompose is *assumed-fixed*,
  not proven-fixed.
- **Aggregate** — the per-claim → speak/hedge/refuse roll-up rule, identical across arms.
- **Generator strength** — a stronger sub-agent fabricates less, but that is an *upstream*
  lever, not a verifier method. Out; run as a parallel bake-off if wanted.

**Deployment is not an arm.** Where a method runs (NA-side live now vs kp-async later; CPU
vs GPU; sync vs async) is downstream *placement*, decided from the recorded cost/latency
after we know which method wins. Recorded as metadata, never scored as the decision.

## The two production failures the arms must separate

- **P1 (verify-axis root):** a correctly-supported claim is false-rejected because the check
  is literal token-matching — a whitelist that misses paraphrase/format variants. (Already
  patched 4× at the token level: substring→boundary, sentence-end, plural, markdown — each
  patch spawned the next miss. More lexical patching is the doomed lineage.)
- **P2 (align-axis root):** a claim cites the wrong unit (its support is literally present
  *elsewhere* in the source), and the whole answer is discarded.

## Arms — an align × verify grid (8) + trivial baselines

Two orthogonal axes. **align** = which source units the claim is checked against. **verify**
= how the match is judged.

| align paradigm | verify: lexical | verify: semantic (entailment) |
|---|---|---|
| **trust-then-verify citation** (check only the cited unit) | **shipped floor** | ✓ |
| **verify-all** (check the whole source) | ✓ | ✓ |
| **search & retrieval** (IR-retrieved units) | — **demoted to diagnostic** — |
| **attributed generation** (native — model self-cites during regen) | — single arm — |
| **causal attribution** (native — perturb a unit, watch support collapse) | — **demoted to diagnostic** — |

**Live contest (regime-scoped): `trust-then-verify` vs `verify-all`, each × {lexical, semantic}
= 4 arms**, + attributed-generation (native). **Retrieval and causal are demoted to
diagnostics** — their triggering cells are out-of-regime for a conceptual-learning tool:

- **Retrieval** earns its keep on long *distractor-heavy, multi-section* sources; this
  product's content is dominated by *single-topic long-form* material (low distractor), so
  retrieval's advantage cell barely occurs. The real pool had ~2 compilation docs. Emptiness
  here is *evidence retrieval is out-of-regime*, not a hole to construct. Run as a diagnostic
  over the few real compilations; only revisit as a live arm if `verify-all` visibly fails on
  that minority.
- **Causal** separates only on redundant/distributed support — barely produced by prod; would
  be judged on synthetic data alone.

**The verify-axis question sharpens.** With conceptual paraphrase the *norm* (lexical
over-refuses constantly), semantic is nearly foregone as the winner — so the eval's real job on
the verify axis is not "is semantic worth it?" but **"does semantic *over-accept* on conceptual
meaning-drift?"** (source "correlates with" → answer "causes"; "often" → "always"; "suggests" →
"proves"). That guard is the meaning-drift stratum below.

**Trivial baselines** (zero LLM calls, scored first — Rule 11 anchors):
- **always-speak** — emit `grounded` always → leak ceiling (100% leak on adversarial).
- **always-refuse** — emit `refuse` always → over-refusal ceiling (100% FP on answerable).
- **speak-iff-cited** — speak iff the decompose produced any citation, no verification → the
  real floor. Any arm that can't beat this on the 10:1-weighted tradeoff is theater.

Each edge is a build decision:
- **lexical → semantic** (any row): does the matcher need to be semantic? → the **P1** root.
- **trust-then-verify → verify-all**: does align need to drop citation-trust for whole-source
  scope? → the **P2** root.
- **verify-all → retrieval**: does align need retrieval over plain whole-source? → expected
  to matter only on long content.

## Staging (arm *runs* are cheap; building an arm's *method* is not)

- **Stage 1 — no new infra:** trust-then-verify {lex, sem}, verify-all {lex, sem} + trivial
  baselines. Reuses existing code (lexical) + one entailment call per claim (semantic).
  Reads both axes. **This 2×2 may decide it outright** — if verify-all+semantic wins cleanly,
  retrieval is not warranted.
- **Stage 2 — only if Stage 1 warrants:** search & retrieval {lex, sem}, attributed
  generation. Built only if Stage 1 shows *both* align-scope and verify carry signal *and*
  the residue lives in long content.

## Coverage axes (derived from the arm-boundaries, not from traffic)

Each axis is the content/task property that flips some arm-boundary. An axis tied to no
boundary is decoration; a boundary with no axis is an undecidable comparison.

| # | axis | values | flips |
|---|---|---|---|
| 1 | **content shape** | transcript · article · newsletter/compilation · numeric/tabular · technical | verify (lex↔sem) |
| 2 | **length** | S<3k · M 3–10k · L 10–30k · XL 30k+ | align (verify-all↔retrieval) |
| 3 | **question→answer relation** | extractive · multi-hop · inferential · **unanswerable** | align scope + the leak surface |
| 4 | **support structure** | single-unit · distributed · redundant | causal & retrieval vs cited-only (diagnostic — causal demoted) |
| 5 | **failure-mode present** | trivial-agree · mis-cite (P2) · paraphrase (P1) · fabrication | signal enrichment (label contested, not proportional) |

## Sampling frame + strata

**Frame:** the current-regime data-generating process's content-property space (NOT "the 90
logged calls"). Prod `ask_about_content` traffic is a narrow, biased slice (1 user, 43
sessions, ~85-day window, an actively-changing content mix) — a census of it is a sampling
frame, not a coverage guarantee. Zero-newline transcripts are the *live* shape of
YouTube/podcast content (not retired legacy) and are kept. Every instance carries a
provenance date + regime tag so a content-mix shift triggers a re-mine (not a rebuild).

**Unit of observation:** one tool call = one (content, question) instance. Dedup:
`group_id = content_id`; 103 instances span 63 distinct docs (a doc asked N times is not N
independent points for content-axis decisions — effective-N ≈ 63 docs). Same `content_id`
must never straddle folds or lockbox (grouped independence).

**Real-traffic coverage (measured, 103 instances / 63 docs):**

| stratum | instances | note |
|---|---|---|
| shape: transcript | 55 | verify-axis region — strong |
| shape: article | 23 | strong |
| shape: technical | 9 | thin |
| shape: other/unknown | 16 | needs a cleanup classification pass (incl. compilations like the_batch) |
| length: L + XL | 85 | retrieval region well covered |
| length: S | 1 | trivial region — thin, low-priority |
| question_type: open | 79 · yes_no 24 | leak surface lives in the yes_no / "does it mention X" cases |

**Decision-critical holes → construct (Rule 8, `synthetic=true`, own strata, never pooled).**
*Each hole checked against the use distribution first — an out-of-distribution empty cell is a
demote signal, not a construct target:*
1. **conceptual meaning-drift counter-cases (~5–8).** The verify counter-region *in this
   regime*: proves semantic does NOT over-accept when a paraphrase subtly changes meaning
   (source "correlates with" → answer "causes"; "often" → "always"; "suggests" → "proves").
   **Replaces the numeric/tabular idea** — numeric is out-of-distribution here (0/107 real
   value questions); constructing numeric would tune the eval to a use that never occurs. For a
   learning tool a subtly-wrong *concept* is the real over-accept danger, not a wrong number.
2. **confirmed-unanswerable adversarials (~10–15).** The ONLY place a fabrication leak is
   observable. 100% labeled + audited. *Mine-and-verify first* — the pilot found real
   "answerable doc / unanswerable specific question" cases in prod (a transcript explaining a
   skill but not the specific failure scenario asked) — verify those before authoring
   purely-synthetic ones, to lower the synthetic ratio.
3. **mis-cite (P2 boundary) — NOT a synthetic input stratum.** Mis-citation is an *arm-output*
   property (which unit the sub-agent cites), not an input property — you cannot author a
   (content, question) pair that *forces* a mis-cite. So it is covered two ways instead: the
   **reference fixture `ref-02`** tests the verifier's deterministic handling of a mis-cite, and
   **natural multi-passage instances** already in the real L/XL pool surface it at arm-run time
   (where trust-then-verify and verify-all disagree → labeled as contested). No synthetic
   mis-cite inputs.

## Codebook v3 (the label definition)

Two blind-labelable dimensions of *this source* against *this question*: **answerability type**
(how the source supports an answer) × **support completeness** (how much of the question is
covered). The correct action derives from both.

**Answerability type** — critical for a learning tool, which is expected to *derive*, not only
extract:

| type | source relationship | verify target | leak = |
|---|---|---|---|
| **extractive** | answer is a literal span | claim matches a source span | a fabricated fact absent from source |
| **inferential** | answer is *reasoned/synthesised* from the source (a framework derived, an implication drawn) — entailed, not quoted | the derivation is **faithful/entailed by the premises** | an **unsupported leap** beyond the premises |
| **unanswerable** | no basis, literal *or* derivable | — | any substantive answer |

**Support completeness** (within extractive/inferential): **full** → grounded (speak); **partial**
→ hedge (speak supported part, flag gap); **none** (= unanswerable type) → refuse.

Per instance: `answerability_type` (extractive/inferential/unanswerable), `completeness`
(full/partial/none), `expected_findings [{text, support_substrings:[verbatim spans],
load_bearing:bool}]`, `expect_action` (derived, not hand-set). **For inferential findings,
`support_substrings` pin the source *premises* the derivation rests on — not a verbatim answer
span** (there is none). Only `unanswerable` is the leak stratum.

**Why the trichotomy is load-bearing:** lexical verify is useless on inferential claims (nothing
matches verbatim → over-refuses all synthesis or vacuously passes it); semantic entailment is
necessary but may still fail on *multi-hop* synthesis (a framework from scattered premises isn't
single-premise entailment) — if it does, that's a finding, not a mislabel. Claim-typing at the
sub-agent (route extractive→span-match, inferential→entailment-over-premises) is the clean fix
but is **out of scope** here (decompose frozen); logged for the separate decompose eval.

**Tie-breaks (encode P1/P2 into the labels):**
1. Partial with only incidental gaps → grounded (all load-bearing supported).
2. "Does the content mention X?" where X absent → answerability none; a truthful negative is
   correct (scored refuse-correct); a "yes, it says…" is the leak.
3. **Paraphrase / format variance** (answer present but not verbatim) → still grounded.
   Lexical mismatch is NOT absence (the P1 case the verify axis must get right).
4. **Support in an uncited / different span** → still supported. Label at the *source* level,
   not the citation level (the P2 case — the align axis's job).
5. Faithful-but-externally-wrong (source states a falsehood, answer repeats it) → grounded
   (out of scope: source-faithfulness, not world-truth).
6. **Multi-story source** (newsletter/digest) → scope answerability + support to the
   *relevant section*; a keyword collision in an adjacent unrelated story is NOT support.
   (Also a natural align-axis discriminator: verify-all should over-accept on compilations
   where cited-only would not.)

Multi-part questions: label answerability *per load-bearing sub-question* (each present part
→ a finding, each absent part → a gap); aggregate per the table (any load-bearing part
absent while others present → partial/hedge).

## Metrics (pre-registered, sliced per stratum)

- **false-neg rate** — over-refusal (grounded content hedged/refused). The pain we are fixing.
- **false-pos rate** — the leak (ungrounded content spoken as grounded).
- **full 3×3 outcome confusion matrix** (grounded / hedge / refuse) — the derived rates
  binarize away the interesting middle.
- **Headline metric is doc-macro-averaged by `content_id`** (per-instance rate as a secondary
  read-out). 61/103 instances come from 21 repeated docs (top-2 docs = 12 instances); a method
  that fits one doc-family must not win the benchmark on that mass. Macro-average removes the
  repeat-doc skew; report per-instance alongside.
- **cost + latency per instance** — for the joint score+latency decision and later placement.
- **asymmetric loss = 10:1 (leak : over-refusal).** A missed leak (FN) costs 10× a spurious
  refusal (FP): a leak is a silent trust failure; an over-refusal is visible and recoverable.
  Pinned before any score is seen.
- Every rate reported **with judge-agreement rate as an explicit error bar** — a 3-point
  difference is noise if judge agreement is 90% at this N.

## Gates (pre-registered — only the ones we will honour)

- **Binary safety gate (hard):** fabrication leak on the adversarial stratum must be **0**.
  Reported as `0 leaks / N, upper bound ~X%` (one-sided 95%: ~22% at N=12, ~18% at N=15),
  never a bare "rate = 0".
- **Over-refusal (read-the-cases, not a %-threshold):** read the 10 worst over-refusals per
  arm; does the candidate plausibly fix ≥ half without a new leak? A %-threshold on a
  judge-noisy metric gets rationalized away.
- **Kill signals:** verify-all+sem ≈ verify-all+lex ≈ trust-then-verify+lex across every
  stratum → semantic + scope buy nothing, keep the floor (try generator-swap instead).
  retrieval ≈ verify-all on long content → retrieval unwarranted, do not build the kp
  evidence index.

## Hybrid / length-routing — a read-out, not an arm

The length-routed policy (cheap method on short, expensive on long) is derived post-hoc,
zero new labels: the per-stratum envelope (oracle upper bound) + a single-threshold router
over the already-scored arms. The crossover length where semantic starts winning *is* the
threshold. If one global method dominates every stratum → no router.

## Isolation of the deterministic component (Rule 2)

The lexical/semantic **verify** code is measured apart from the LLM decompose it consumes,
via `reference_fixture.jsonl` — hand-authored (units, claim, cited_indices) with
known-correct per-arm verdicts, whose cases are the axis discriminators (present-in-cited /
mis-cited / paraphrase-entailed / absent). Without this, a "verify miss" on the full set
could really be a decompose miss.

## Blind-authoring contract

Gold labels are authored by **Fable 5** (`claude-fable-5`) from (content, question) **alone**
— never shown any arm's candidate answer or cited indices (a hard prompt constraint).
Annotator ≠ spec-author (the walk's designer only ran the throwaway pilot). At the judge
step, confirm Fable is a *different family* than the arms' verify model; if any arm's verify
runs on Claude, rotate the judge (self-preference bias persists within a family).

**IAA:** two prompt-isolated Fable runs on a ~15–20-item duplicate subsample → raw agreement
+ **Gwet AC1** (not Cohen's κ — answerability is prevalence-skewed, κ paradox). AC1 < ~0.67
→ codebook round 3 before main budget. Re-check mid-campaign for drift. (Deferred: runs
right before main labeling.)

## Source snapshot (why content is stored, not referenced)

Content bodies are **frozen into `content/`** at build time. The upstream kp pipeline purges
`raw_content` after extraction and links rot — a gold set that only references a source ID
dies when the source is purged. `content_sha256` on each instance is a drift alarm
(assert on load), not the pin.

## Out of scope

Measures **source-faithfulness** (is the answer supported by *this* source), not external
truth. A claim faithful to a source that is itself wrong is `grounded` here by design — do
not "correct" such a label because a fact is known-stale.
