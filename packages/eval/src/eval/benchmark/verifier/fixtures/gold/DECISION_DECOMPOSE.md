# Decompose A/B — result (inferential grounding)

**Decision-support only (successor to [`DECISION.md`](DECISION.md), same DO-NOT-MERGE branch).**
This records what the decompose A/B concluded. The standing verifier release gate remains
`../verifier_golden.yaml`. The verifier is **frozen** here at trust-then-verify + semantic
entailment (the [`DECISION.md`](DECISION.md) winner); this eval tests the **decompose**.

## The decision

`DECISION.md` pinned the residual over-refusal to **inferential** (derived-answer) claims and
handed off one question: does teaching the sub-agent decompose to (**C**) type each claim
extractive-vs-derived and (**D**) cite the *full premise set* for derived claims reduce
inferential over-refusal **without** adding leak — measured through the frozen verifier?

## What was built + measured

- **Gold enrichment.** `DECISION.md`'s gold had 1/64 inferential — unusable. Added a
  25-instance **inferential stratum** (`inferential_gold.jsonl`): 16 supported-inferential +
  9 authored-leap questions, generated from the frozen real content, filtered to this user's
  observed ask-pattern (median-20-word *what/how/does* + named specifics), then **blind-labeled**
  by Opus subagents (codebook v3, cross-family from the gpt-4.1-mini arms). Final labels: 17
  grounded / 8 refuse. IAA (two independent blind runs, 13-item subsample) = **13/13**.
- **Reach check.** All 9 leaps produced claims that reached the verifier (0 inert) — unlike
  `DECISION.md`'s 12 unanswerable adversarials, which the decompose refused upfront (inert).
  This stratum can actually observe a leak.
- **Arms** (all through the frozen trust-then-verify + semantic verifier):
  - **baseline** — the shipped decompose (one "main point" cite per claim), run **twice**.
  - **typed (C+D)** — types each claim + cites the full premise set for derived claims, run **twice**.
  - **typed + decontext** — same, over decontextualized (anaphora-resolved) units.

## Results — inferential stratum (n=25; 17 grounded / 8 refuse)

recall = of what it should speak, how much it did · precision = of what it spoke, how much was right

| arm | recall | precision | leak (FP) | over-refuse (FN) |
|---|---|---|---|---|
| baseline run 1 | 0.47 | 0.53 | 7/8 | 9/17 |
| baseline run 2 | 0.53 | 0.60 | 6/8 | 8/17 |
| **typed (C+D) run 1** | **0.71** | **0.75** | **4/7** | **5/17** |
| **typed (C+D) run 2** | **0.71** | **0.75** | **4/8** | **5/17** |
| typed + decontext | 0.65 | 0.73 | 4/8 | 6/17 |

## Findings

1. **The premise-complete-citation prompt is a robust, cheap win — but not the mechanism we designed.**
   Typed clears baseline on *every* metric (recall +0.18–0.24, leak −2–3, over-refusal −3–4), and
   is **identical across two independent runs** (0.71/0.71) while baseline swings 0.47→0.53. The
   gap exceeds the decompose run-variance band, so the effect is real, not a lucky draw. Bonus: the
   premise-emphasis prompt also **reduces decompose variance** (0 aggregate flip across its two runs
   vs baseline's 8/25) — more consistent citation → more deterministic verification. **Build the
   premise-complete-citation instruction** (prompt-only, no schema, no new infra).

2. **C (claim-typing) is inert on gpt-4.1-mini — the routing never fired.** Across all typed runs
   the sub-agent tagged ~every claim `extractive` (derived-typed = 1/46 and 6/51), even on genuine
   synthesis: when the model synthesises, it states the conclusion flatly as if quoting the source,
   so it self-labels extractive. The `derived → cite-full-premise-set` branch therefore never
   triggered. **The win came from the prompt's *general* premise-emphasis, not the type-routing.**
   Do not ship the type tag as designed; if real claim-typing is wanted it needs a separate
   classify-then-cite call or a stronger model (a follow-up arm, not this build).

3. **Decontext buys nothing here — scoped, not universal.** typed+decontext (0.65) ≈ typed (0.71),
   within noise, with flips in both directions (the rewrite fixes some, breaks others). Reason: under
   **trust-cited + semantic**, the sub-agent cites the unit that *contains* the entity, so the cited
   premise already carries its context — anaphora resolution is redundant, and the entailment judge
   resolves mild anaphora itself. Decontext's real job (make a unit stand alone when pulled out of
   context by **retrieval**) doesn't apply because we don't retrieve. It would likely matter under a
   lexical verify path or a retrieval-based align — **not** this config. Matches the kill-signal that
   was pre-registered for it (arm3 ≈ arm2 → don't build).

4. **New safety finding `DECISION.md` could not see: the frozen verifier is weak on inferential.**
   Baseline leaks **7/8** tempting leaps and over-refuses **9/17** supported. `DECISION.md` concluded
   leak ≈ 0 only because its adversarials went inert; on live inferential traffic the verifier is bad
   on *both* axes. The premise prompt helps but **the leak is not solved** — typed still leaks **4/8**:
   the semantic entailment judge over-accepts about half the plausible leaps (a tempting derivation the
   source discusses but never licenses). **Premise-citation is not the leak fix.** The residual leak is
   an *entailment-judge* problem — it needs a stricter entailment prompt or a leap-specific guard, and
   that is the next investment, separate from the decompose.

## Caveats (do not over-read)

- **n = 25, single model.** gpt-4.1-mini only; C's inertness is a property of *this* sub-agent, not a
  universal claim. A stronger model may type its own claims.
- **The stratum is contested-shaped and synthetic-question.** Supported/leap were authored from real
  content (never pooled with the real-traffic headline) and blind-labeled; real inferential traffic is
  thin (~3–6/103 genuine), so this measures the *regime* more than its prevalence.
- **Entailment-judge circularity on the leak metric.** The leak count depends on an LLM entailment
  judge doing the same task the verifier does; the 4/8 residual leak is directional. A different-family
  audit of the leap verdicts would tighten it.
- **The verifier stayed frozen.** Re-running against a *materially* better verifier (a hardened
  entailment step, per finding 4) is cheap — gold is immutable (`inferential_gold.jsonl`).

## Two frontiers (ranked)

1. **Harden the entailment judge against plausible leaps.** The 4/8 residual leak is the real safety
   gap — bigger leverage than any further decompose work. Stricter entailment prompt (reject
   modality-shift / superlative / unlicensed-causal) or a leap-specific second check, re-scored on this
   immutable gold.
2. **Real claim-typing, if wanted.** A separate classify-then-cite decompose call (not single-prompt
   self-typing) to test whether genuine derived-routing beats the incidental premise-emphasis. Lower
   priority — premise-emphasis already captures most of the recall.

## Reproduce

- Enriched gold: `inferential_gold.jsonl` (blind Opus labels, codebook v3).
- Baseline arm: `python -m eval.benchmark.verifier.arm_harness` path (frozen decompose) over the
  inferential inputs → `arm_runs_inferential/baseline_decompose*.jsonl`.
- Typed / decontext arms: `python -m eval.benchmark.verifier.typed_arm [decontext]` →
  `arm_runs_inferential/typed*.jsonl`.
- Phase-2 claim/grain arms (below): `python -m eval.benchmark.verifier.claim_arm
  [build|oracle|dump|augment|narrative-build|layered|section-build|section|score]`.

---

# Phase 2 — citable-unit / grain reroute (does moving off raw source help?)

Phase 1 (above) held the citable unit fixed at **raw source lines** and changed the
decompose *prompt*. Phase 2 asks the orthogonal question the residual over-refusal
provoked: **is the raw source line the wrong unit to cite against?** Motivated by two
hypotheses — (a) that kp already emits atomic, decontextualized source-claims, so
routing citations through *those* might ground inferential answers better; (b) that on
**long** content the premises get lost-in-the-middle, so a smaller/summarized unit
might recover them. The verifier stayed FROZEN (trust-then-verify + semantic); only the
**citable unit** changed. Scored on the same immutable 25-instance inferential gold.

## Arms (all vs the frozen semantic verifier, same gold)

- **A0** baseline decompose, **A1** premise-prompt decompose — Phase-1 arms, raw lines.
- **B-oracle / B-dump** — cite kp source-**claims** (oracle = only the gold-relevant
  premise-claims, hand-fed; dump = all of the content's claims). Claim store = kp's
  SHIPPED `extract_claims_task_v1.md` run over the 25 contents (gpt-4.1-mini, same model
  kp uses), frozen to `claim_store_inferential.jsonl` — a faithful mock, not an idealization.
- **B-layered** — the whole-doc extraction **narrative** (`narrative_v1`) as scaffold +
  claims as the citable unit.
- **B-augment** — raw lines (A1's unit) **+** the oracle premise-claims *surfaced* in the
  instruction as a salience layer (verify path byte-identical to A1).
- **B-section** — content chunked into **sections** (markdown-header / fixed-window),
  each summarized; sub-agent reads *section summaries + oracle claims*, cites at mixed
  grain (section for a derived point, claim for an extractive fact); a section citation is
  verified against its **raw span** (honest — never against the synthesized summary).

## Results (n=25; 17 grounded / 8 refuse)

| arm | precision | recall | leak (FP) | over-refuse (FN) |
|---|---|---|---|---|
| **A1 raw self-cite (Phase-1 winner)** | **0.75** | **0.71** | **4** | 5 |
| B-oracle (claims, hand-fed) | 1.00 | 0.35 | 0 | 11 |
| B-dump (all claims) | 0.69 | 0.53 | 4 | 8 |
| B-layered (narrative + claims) | 0.73 | 0.47 | 3 | 9 |
| B-augment (raw + oracle salience) | 0.68 | 0.76 | 6 | 4 |
| B-section (sections + claims, mixed grain) | 0.65 | 0.76 | 7 | 4 |

## Findings

1. **No reroute beats A1 on the leak-averse objective — recall and leak move together
   along one grain→looseness curve.** Ordered by unit breadth: atomic claim (B-oracle/dump,
   recall 0.35–0.53) → **raw line (A1, 0.71)** → section (B-section, 0.76) → whole-source
   (recall 0.95 in the PREREGISTRATION verifier-arch run). Each step looser grounds *more*
   and leaks *more*. At a 10:1 leak:over-refuse weighting the loss is A1 **45**, B-augment
   64, B-section 74 — A1 is the balance optimum. This is the DECISION.md "align axis is
   looseness" finding, now confirmed at finer resolution.

2. **Atomic claims are too fine to ground a DERIVED answer — the structural reason the
   claims-only arms collapse.** A derived answer isn't entailed by any *single* atomic
   premise-claim, and the frozen verifier checks per-claim. Hand the sub-agent only the
   gold premises (B-oracle) and it produces **zero claims and refuses on 5 of 17 grounded
   instances** — the raw article context that lets it *see* the answer is derivable is gone.
   B-dump/B-layered inherit this. Precision is perfect (leak 0 for oracle) only because it
   speaks solely when the atoms trivially carry the answer.

3. **Section grain fires but leaks — a broad unit rubber-stamps the leaps.** B-section's
   citations actually used sections (43 section-cites vs 17 claim-cites — the mechanism
   engaged, unlike Phase-1's inert typing), and it recovered some long-content hedges. But
   it **leaked 7 of the 9 leap questions**: a leap ("was the $5B overrun *caused by* the
   cracks?") lands in a section that mentions both the cracks and the $5B, so the section
   entails the causal leap the source never licenses. Mid-grain = looser check = more leak.

4. **The long-content over-refusal is real but NOT grain-fixable — hedges and leaps are
   entangled.** A1 grounds only 4/8 long grounded instances (the longest, 663-source-line
   docs, all *hedge*). But the same looseness that recovers a *buried real derivation* also
   grounds a *plausible leap* — they live at the same grain. No citable-unit change
   separates them. Only a judge that can tell a real buried derivation from a plausible leap
   can. That is the entailment judge (Phase-1 finding 4). **The exploration re-points, with
   stronger evidence, at the same frontier: the verify judge, not the decompose or the unit.**

## Verdict

**Kill the claim-store reroute, the grain variants, and Phase-2 retrieval.** Oracle, dump,
layered, augment, section — every one either over-refuses (too tight) or leaks (too loose);
A1 dominates on any leak-averse weighting. The next investment is the **entailment judge**,
not a different citable unit.

---

# What to build for v2 (the shippable path)

Context: v1 (`ASK_ABOUT_CONTENT_VERIFY`) is deployed but **disabled in prod** — its
over-refusal makes `ask_about_content` unusable (the shipped trust-cited+lexical verifier
grounds ~1 in 5). v2 is the composed winner of all three eval rounds, and it needs **no
architecture change**:

- **Decompose:** the **premise-complete-citation** prompt (Phase-1 A1) — for a reasoned
  answer, cite *every* source line the reasoning rests on. Prompt-only. This is both the
  recall mechanism (inferential over-refusal 9→5 vs baseline) and the upstream safety gate
  (the decompose refuses fabrications before verify even runs — all 12 planted adversarials
  in the verifier-arch run were refused at decompose with 0 claims).
- **Verify:** **trust-cited + semantic entailment** (the DECISION.md winner) — check the
  *cited* unit by entailment, not lexical token-match. Small code: port the eval's
  entailment step into prod `grounding.py`. Run **lexical-first, semantic only on the claims
  that fail lexical, in parallel** → adds **zero** LLM round-trips when lexical passes and
  **one** parallel round-trip otherwise. Fits the deep-dive tool's latency budget (it
  already loads full content and is not a fastest-path turn).
- **Verified response = hedge, not hard-refuse.** Map an ungrounded claim to a **hedge**
  (speak the grounded part, soft-flag "the source doesn't clearly say X"); reserve hard
  **refuse** for the fully-unsupported / unanswerable case. This is the single change that
  makes v2 usable where v1 wasn't — v1 hard-refused. The verifier is a *second* line of
  defense (the decompose is the real gate — DECISION.md), so it should not hard-gate.
- **Architecture:** none. No claim store, no retrieval, no sections, no typing — all tested
  and killed. v2 = one prompt change + a small verify addition + a response-mapping change.

**Residual to monitor, not block on:** long-content hedge (A1 4/8) and inferential
over-refusal (5/17) are improved but not solved. The fix is the entailment judge (below),
not more architecture — do not gate v2 on it.

## Real-traffic ship gates — usability + leak (both cleared)

Two gates run on the real prod (content, question) pairs (mined from `tool_calls`), not the
synthetic gold — the direct ship signal.

**Usability gate (n=87 real pairs, shadow-run of full v2):** v2 speaks-substantive on **96%**
of answered questions (≥1 grounded claim → hedge speaks the grounded part) vs v1's **27%**
(all-claims-grounded-or-blanket-suppress). Overall speak-rate v1 25% → v2 90%. **56 real
answers v1 would have suppressed, v2 speaks.** This is the exact failure that disabled v1, fixed.
The hedge-render is the lever; the semantic verify also pulls weight (recovered 176 claims over
the 87). Latency: decompose p50 5.3s / p95 11s (reading the full content — the floor, not the
verifier), + ~1 parallel round-trip for verify.

**Leak gate (cross-family audit, n=30 pairs → 56 audited claims):** two independent judges
(Opus = Anthropic, codex = OpenAI) agreed **8/8** — flagged the same 5 leaks, passed the same 3
controls. Leak rate **5/56 ≈ 9%** (single-run, Wilson upper ~18%). **The leak channel is the
LEXICAL fast-path, not the semantic judge:** lexical-passed claims leaked **25% (3/12)**,
semantic-recovered only **4.5% (2/44)**. Lexical matches tokens, so it passes **fabricated
attributions** the tokens don't license — e.g. *"a gaming company **uses** Airflow's Task State
Store"* when the source only says the company *described the pain* and the feature is the
article's *general* solution. Semantic entailment catches exactly these; lexical structurally
cannot. (Reconciles with the gold's "semantic leaks 4/8": that was the *adversarial* stratum;
real traffic has few planted leaps, so real semantic leak is low.)

**Design change the leak gate forced:** v2 verify must run **semantic entailment on ALL claims**,
not lexical-first-semantic-on-fail. The lexical-first shortcut was a latency optimization and it
IS the leak hole (lexical-pass claims skip the semantic check that catches their fabricated
relations). Semantic-on-all is still ~1 parallel round-trip (cited-units-only) and projects leak
down toward ~4.5%.

**KOS verdict (framing §7/§9.1):** v2 > v1 confidently — over-refusal (annoyance axis) fixed
27%→96%, AND leak (deception axis, framing-weighted-worse) low + cross-family-confirmed + main
channel fixable via semantic-on-all. Both axes measured on real traffic.

## Firm v2 build spec

1. **Decompose:** premise-complete-citation prompt + claim-shape guard (state the fact, never
   "mentioned in line N" — see the framework/enumeration note below).
2. **Verify:** semantic entailment on **ALL** claims (NOT lexical-first — the leak gate killed that
   optimization); run the per-claim entailment in parallel against each claim's cited units.
3. **Render:** hedge — speak the grounded claims + flag the ungrounded; hard-refuse only when 0
   claims ground. This (not the verify method) is the usability lever.
4. **No architecture change** (no claim store / retrieval / sections — all killed in Phase 2).

## Real-traffic reality-check (the 4 v1-enabled prod cases)

The synthetic gold is powered but synthetic; the one session where v1 ran live
(`newsletter-dac7acf6a509`, 2026-07-13, before the flag was turned back off) gives 4 REAL
`ask_about_content` calls to replay v2 against — two over-refusals + two controls. Replayed
the recorded sub-agent answers (and a v2 re-decompose) through v2's verify:

| case | question shape | v1 (prod, spoke nothing) | v2 (premise-decompose + semantic + hedge) |
|---|---|---|---|
| use-cases | derived / multi-part | refused | **grounded, 4/4 claims** — full recovery |
| list-operators | enumeration | refused | hedge (see caveat) |
| prevents-hallucination | genuinely-absent *(control)* | refused | **refuse** — correct, no leak |

Findings (n=4, single-run — anecdote-grade, directional):

- **v2 recovers the decisive over-refusal fully** — the use-cases answer v1 blanket-suppressed
  now grounds all 4 claims and speaks. This is the exact failure that disabled v1.
- **The control stays safe** — the genuinely-unanswerable question still refuses; the
  premise-decompose did not fabricate to fill it.
- **The bigger real-traffic lever is the HEDGE-RENDER, not the semantic verify.** Both v1
  over-refusals had ≥1 solidly-grounded claim (the gaming-Databricks use case; the
  LLMSchemaCompareOperator answer) that v1's blanket "I can't back this" *threw away*. v2's
  hedge speaks the grounded part. On these real cases the semantic step recovered nothing
  extra — the residual failures were **mis-citations**, not paraphrase over-refusals (semantic
  fixes paraphrase, not a wrong pointer).
- **v2-build caveat surfaced by the list-operators case:** the premise-emphasis prompt, tuned
  for *derived* claims ("cite the full premise set"), **degrades on enumeration questions** —
  it emitted degenerate meta-claims ("The LLMSchemaCompareOperator is mentioned in line 66")
  with *correct* citations that verify rightly rejects (the source states what the operator
  *does*, not "it is mentioned in line 66"). The base decompose produced a better substantive
  claim here. v2 needs a **claim-shape guard** (state the fact, never "mentioned in line N")
  and may want the base prompt on list-shaped questions.

## Framework/structure questions — an uncovered common type (v2 gate + next eval round)

Probing v2 on **"framework/structure" asks** ("what are the components of X?", "describe the
architecture", "what steps/structure does the author lay out?") surfaced a coverage gap:

- **It is the single most common inferential shape — 29% of real prod `ask_about_content`
  questions (25/87 unique)** — yet the inferential gold has **1/25** of this shape. So A1's
  0.71 recall **never measured the most common type.**
- **The failure I first reported ("v2 over-refuses framework, e.g. LLMos 0 claims on a 70k-char
  doc") was largely single-run decompose noise.** A re-run grounded the same 5 real framework
  questions **5/5** (including the two that had refused). Do NOT inherit the "systematic
  over-refusal" read — it was one unlucky ~32%-flip draw. Framework asks are not reliably failing.
- **But a real signal appeared on a different axis — coverage.** On "what functions/components
  are the harness?" A1 grounded **1/1** (named one component and stopped — technically grounded,
  a thin answer); B-dump grounded **6/6** (enumerated six). For enumeration questions the quality
  bar is **completeness**, and pre-extracted claims (B-dump) may assemble a fuller component list
  than raw self-cite hunting across a long doc. Not certifiable from single runs.

**Two requirements this forces on the framework eval round:**
1. **Multi-run per arm.** The ~32% decompose flip swamps arm differences at n=1 — single-run
   framework results are worthless. k≥3 runs, report mean + spread.
2. **A coverage metric, not just grounded/hedge/refuse.** The current outcome scorer can't see
   under-answering (A1's 1-of-6 "grounds"). The framework stratum must score **component-level
   precision/recall** against a reference component set.

**Status:** v2 must NOT be certified on the framework/structure type until this is measured; it
is the next eval round (its own stratum + arms, below). The killed arms (B-dump, B-section) may
win *here* even though they lost on causal-derived questions — framework asks are a different
regime (cooperative enumeration + coverage over long content, no adversarial-leap risk), so the
leak-averse verdict that killed them does not transfer. This is question-type-conditional and may
imply a router, not a single arm.

---

# What a later revisit should re-examine (eval caveats)

The Phase-2 kill is directional, not certain — the alternatives were tested under
constraints that may have **undersold** them. A future architecture+eval pass should give
them their best shot before treating the reroute as permanently dead:

1. **Single decompose run (~32% outcome flip between identical runs).** Recall deltas under
   ~0.05 are noise — B-augment/B-section 0.76 vs A1 0.71 is *within* the band and NOT a
   certified difference. Only the large gaps (oracle 0.35, layered 0.47) are trustworthy.
   Certification needs k runs/arm.
2. **Alternatives ran under A1's decompose prompt, un-tuned for their unit.** Each arm tests
   the *architecture* under a fixed prompt, not the best-possible version of itself. A
   section/claim-native prompt might lift the reroutes.
3. **Mock stores use gpt-4.1-mini (the weak model).** Claim store, narrative, and section
   summaries were all extracted by the same cheap model. A stronger extractor (or kp's real
   pipeline once it adds derived claims) could change claim/section quality — the verdict is
   scoped to gpt-4.1-mini-quality extraction.
4. **kp emits no DERIVED claim.** The one untested reroute is **B-derived**: kp synthesizes
   the *conclusion* (with its premise set), so the sub-agent retrieves+verifies a pre-made
   derivation instead of re-deriving from atoms. Phase-2 elevates this as the sole surviving
   claim-store hypothesis — but it's a kp feature that doesn't exist.
5. **Oracle selection = lexical token-overlap** against gold `support_substrings`. Imperfect;
   a semantic selector might raise the oracle ceiling (though the 0-claims-from-3-premises
   cases suggest the failure is derive-from-atoms, not sparse selection).
6. **The entailment judge is both the suspect AND the measure.** Leak/ground labels come from
   the same `_entail` call the verifier uses, so "7/9 leaps leaked" is measured by the
   component under suspicion. A **different-family** audit of the leap verdicts is the missing
   check — and is itself the frontier (a stricter entailment prompt that rejects
   modality-shift / superlative / unlicensed-causal, re-scored on this immutable gold).
7. **Section boundaries are crude** (markdown headers / fixed windows). A semantic chunker
   might align sections to derivations better — though the leak (a broad section entails a
   leap) is structural to any mid-grain, so unlikely to flip the verdict.
8. **n=25, synthetic, contested-shaped.** Measures the inferential *regime*, not its prod
   prevalence (real inferential traffic is thin, ~3–6/103). Absolute rates are not prod rates.

**The frontier (unchanged, now better-evidenced): harden the entailment judge against
plausible leaps.** Everything converges on it — it is the residual leak (4/8 in Phase 1,
7/9 under section grain), and it is the only lever that can separate a buried real
derivation from a plausible leap without trading recall for leak. Re-score any judge change
on the immutable `inferential_gold.jsonl` + `claim_store_inferential.jsonl`.
