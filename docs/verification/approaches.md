# Approaches to verifying the agent's response

What can go wrong, what we do today, what we **built then retired**, and what we
considered but didn't build (with the why-not). Scope is the `ask_about_content`
drill-down tool (see [`README.md`](README.md)). Dates are release numbers or
finding dates; the decisions behind these are in [`decisions.md`](decisions.md),
the evals that judged them in [`evaluations.md`](evaluations.md).

## The failure-mode taxonomy (what every approach is measured against)

| # | Failure | Detect by |
|---|---|---|
| F1 | Content not found / empty body | **code** |
| F2 | Degenerate chunking (giant or over-split units → citations can't localise) | **code** (unit-length stats) |
| F3 | Uncited claim (no `cited_indices`) | **code** |
| F4 | Dangling citation (index outside `[0, n_units)`) | **code** |
| F5 | Miscited (index in range, but the cited line doesn't support the claim) | **judge** |
| F6 | Fabrication (asserts what no source line supports) | **judge** |
| F7 | Overstatement (source hedges "may / preliminary"; claim states it as fact) | **judge** |
| F8 | Marker leak (`rendered_answer` contains `[i]` markers, read aloud by TTS) | **code** (regex) |
| F9 | Speaks beyond claims (prose asserts what no claim covers) | judge |
| F10 | Off-question (true, cited, but answers a different question) | **judge** |
| F11 | False refuse (source has/derives the answer; model wrongly says "I don't see that") | **judge** |
| F12 | Answers when it should refuse (source silent, model answers anyway) | **judge** |
| F13 | Padding / over-length for the question type | code (length) + judge (relevance) |
| F14 | Low coverage (drew on too little of the source) | code |
| F15 | Redundant repeated calls (same question re-asked) | code |
| F16 | Sub-agent exception | **code** (covered by retrieval-success scoring) |
| F17 | Slow sub-agent call | code (covered by latency scoring) |

**The load-bearing split.** Code-detectable failures (F1–F4, F8, F14) check that a
citation is **present and in range**, never that it is **true**. Every failure
that actually misleads the user (F5–F12) is **semantic** and needs an LLM judge.
Code proves a pointer exists; only a judge proves it's honest. This is why
verification runs on two tracks — cheap deterministic live, semantic offline.

**Answerability is a trichotomy, not a binary** (from the gold-construction work).
A question is **extractive** (answer is a source span), **inferential-derivable**
(answer follows from the source by a licensed inference — legitimate synthesis),
or **genuinely-unanswerable** (source is silent). F11/F12 hinge on the middle
class: a *false refuse* is refusing an inferential-derivable answer; an *over-answer*
is treating a genuinely-unanswerable as derivable. In real usage almost nothing is
genuinely-unanswerable (the user only asks about content they fetched), so the
refuse/answer boundary is really "derivable vs unlicensed leap," not "present vs
absent."

**Non-ground claims split six ways** (leap taxonomy, used to label the gold):
fabricated-specific / overgeneralization / misattribution / unlicensed-causal /
number-distortion / negation-polarity-flip. F5–F7 are coarse buckets over these.

## Approach 1 (current, shipped) — make the answer checkable by construction

The tool does not return free prose. It returns a **structured triple** so every
spoken point is tied to a source location.

1. **Load the full source** (`content_md`); missing → "not found", no model call.
2. **Chop into citable units** — sentence-split; any sentence over 500 chars is
   re-chunked into ~320-char word windows (caption transcripts are near
   punctuation-free, which would otherwise yield one giant un-localisable unit).
   The **citation-contract bake-off (2026-07-12)** chose this index-pointer +
   sentence/window shape over verbatim-quote contracts (exact-match and `difflib`
   fuzzy) — verbatim is fabrication-prone and fails on transcripts (~0 newlines).
3. **Number the units** — `[0] … [1] …`; the numbering function is shared with the
   offline eval runners (no prod-vs-eval drift).
4. **One structured LLM call** returning:

   ```
   ContentAnswer:
     claims: list of { text, cited_indices: [int] }   ← generated FIRST
     rendered_answer: str                              ← generated SECOND
   ```

5. **Speak only `rendered_answer`.** Claims are traced, never spoken.

**Why field order is load-bearing (the core mechanism).** Under strict schema
decoding the model emits fields in declaration order, so declaring `claims` first
forces it to commit source-pointed claims **before** writing the spoken reply —
the reply becomes a projection of already-cited claims, not a paragraph citations
are bolted onto. "Grounding by construction."

**Two preconditions worth stating** (both currently hold, neither is free):

- The order guarantee only exists under OpenAI **strict `json_schema`** decoding.
  A structured-output layer can silently fall back to tool/function-calling (no
  order guarantee) for Pydantic-V1 schemas or `gpt-3*`/`gpt-4-*` models. Our schema
  is Pydantic V2 and the model is `gpt-4.1-mini` (prefix `gpt-4.`, not `gpt-4-`),
  so no fallback fires — but a model/schema change could break the mechanism
  silently.
- The input message order is `[preamble, content, instruction]` so the numbered
  source is a cacheable prefix (~50% input-token discount on repeat drill-ins).
  This is *input* order for cache, distinct from the *output* field order for
  strict-decode commitment — both "order is load-bearing," different reasons.

**Known accepted holes in this shape:** the sub-agent's claims are not enforced to
*cover* `rendered_answer` (F9 uncaught by construction); the prompt tells the model
to cite every unit that supports *any part* of a claim (evidence-union), which
smears support across units and means a per-unit verdict silently degrades to
per-claim; and individually-grounded claims can still compose into a false whole
(cross-claim composition, D-FActScore 2402.05629). These bound what "grounding by
construction" actually guarantees.

## Approach 2 (current, shipped) — cheap deterministic checks, live, observe-only

Over the triple, code computes per-session structural signals (uncited / dangling
/ coverage / claim-count) with **no LLM judge** and posts them observe-only — the
tool never gates in production. These catch the structural failures (F3/F4/F8/F14),
not semantic ones. The current live-score redesign (fold uncited+dangling into a
groundedness watch, marker-leak gate, and — per the 2026-07-25 precision-first
decision — take the live board **precision-only**: drop coverage and claim-count,
push the semantic `leak_rate` headline offline) is detailed in `evaluations.md`
and the tracked `SCORE_LEDGER.md`.

## Approach 3 (in progress) — semantic verification by LLM judge, offline

The offline judge is the **relocated Layer-2** of the retired in-tool verifier
(below), not a fresh idea. Its backbone is the standard 4-stage chain
(**Decompose → Align → Verdict → Aggregate**; roots FActScore 2305.14251, SAFE
2403.18802). The semantic failures collapse into two questions: **precision** (of
what was asserted, how much the source supports) and **recall** (of what the
source could answer, how much was wrongly refused). Offline because a per-session
judge is too costly and not yet calibrated to trust unattended.

The working edge (pending decisions, `decisions.md`): the **Verdict scale**
(binary vs ground/hedge/reject — ternary already frozen for the gold), **judge
calibration** vs human labels, and the **align paradigm**. A 2026-07-17 root-cause
screen found that the align×verdict grid is *downstream of a single mis-calibrated
`entail` primitive* (negation-lenient → misses contradictions; over-strict on
bundled cores → over-refuses) — "the lever is primitive calibration, not verify
architecture." So calibration precedes architecture.

## Tried and retired — the in-tool verifier lifecycle (0.46.2 → 0.46.10)

This is the correction the earlier draft got wrong: an in-hot-path grounding gate
was **built, shipped behind `ASK_ABOUT_CONTENT_VERIFY` (default off) at 0.46.2,
iterated across 0.46.2–0.46.5, and removed at 0.46.10** when the tool collapsed to
observe-only. It was a real implementation, not a paper rejection.

- **Two-layer `verify_grounding`.** Layer-1 (lexical): a claim is grounded iff all
  its **hard tokens** (numbers + `"quoted spans"`, exact substring) *and* all its
  **entity words** (capitalised words, matched per-word) appear in its cited units.
  Layer-2 (semantic entailment) was scoped but **never built** — its concern is
  exactly what migrated to the offline judge (Approach 3).
- **Gap-named hedge.** On partial grounding the reply named the *kind* of
  unconfirmed thing ("I can't confirm the figures / names") but never the value —
  so hedging didn't re-plant the wrong specific. A genuinely useful pattern.
- **`_CAP_STOP` stopword filter (empirically forced).** Sentence-initial capitals
  ("They", "State") counted as entities and **false-rejected 43% (9/21) of true
  conceptual claims** in the 2026-07-12 POC; a stopword denylist + dropping the
  claim's own first word collapsed false-rejects to ~0 with no loss of adversarial
  catch.
- **Why it died (the concrete why-not for lexical gating).** Not "paraphrase
  evades it" in the abstract — the real killer was **false-rejecting correct
  answers**. On the ~90%-conceptual question distribution, only ~40% of claims
  carry any checkable token, and a *whole-answer coarse hedge* (one ungrounded
  sibling claim suppresses the entire reply) meant the tool spoke on only **27%**
  of real answers (n=87 shadow-run) — unusable. Tuning over-refusal (clause-final
  numbers, glued version strings, singular/plural drift, markdown-emphasised
  identifiers) only moved it 17%→12%.
- **A semantic v2 was specced and abandoned.** An `_entail`-based partial-speak
  design (speak grounded claims + one scoped caveat) had shadow evidence of
  **speak-rate 27%→96%, leak 25%→4.5%** — and pinpointed that the leak channel
  *was* the lexical fast-path (which structurally can't see "described a problem ≠
  uses the solution"). It was ready to flip when the 2026-07-20 observe-only
  collapse killed it.
- **Companion telemetry, also drained.** Three `verify_*` per-session scores
  (`grounded_rate`, `refuse_rate` counting hedge as over-refusal,
  `unchecked_rate` = claim-weighted auto-passes with no checkable token — the
  rising-line trigger to build Layer-2) plus a ~1-in-5 shadow-dump of auto-passed
  claims. Shipped 0.46.4, drained 0.46.10, fully dead by 0.46.18.

## Considered, not built (named options, with why-not)

- **Cost-cascade / selective escalation** (lexical → compact NLI → LLM-judge on
  borderline only). Confirmed SOTA production shape — most claims clear the cheap
  tier and never reach the judge. The concrete form of the deferred escalation.
- **Compact purpose-built NLI models** (MiniCheck, Vectara HHEM, Patronus Lynx,
  AlignScore, …) instead of an LLM judge — better recall per dollar. **Blocked on
  serving:** NA prod is a CPU-only docker-compose box; the "<200 ms" figures assume
  GPU, which "can kill the NLI tier as designed." A hosted small-NLI endpoint or a
  lexical-only verdict may be the real v1.
- **Embeddings-only similarity gate — explicit do-NOT-build.** Cosine similarity as
  the final grounding arbiter lets semantically-plausible hallucinations pass
  ("The Semantic Illusion," 2512.15068). Judge by *entailment*, not similarity.
- **Self-consistency / SelfCheckGPT sampling — rejected for the hot path.** Sample
  5–6× and check agreement; the multiplier is uneconomical in real time. Triage
  tool, not a gate.
- **Decontextualization (retrieve-with-premise / verify-against-raw).** Store each
  unit twice (raw span + a premise with pronouns/antecedents resolved). DnDScore
  (2412.13175) rule: retrieve *with the premise* (recall), verify *against the raw
  span* (precision) — verifying against the premise self-grounds circularly on
  inserted words. This is the concrete substance behind the "derived / plausible-
  leap" pending item; runs async in kp.
- **Two-level verify-leaf / speak-parent.** Verify at atomic leaves, speak the
  coarse parent, aggregate by abstention. Cheapest as a *second verdict call on the
  failure path only*, not a tree every turn. **Hard prerequisite:** the shipped
  evidence-union prompt smears support across units ("support smearing"), so the
  span-level verdict is dead-on-arrival until the prompt/schema stops unioning.
- **Render-from-claims aggregate (make grounding structural, not scored).** Make
  `claim.text` the actual spoken sentence and build `rendered_answer` server-side
  from the grounded claims + one scoped caveat, so an ungrounded claim can be
  surgically removed. Today `rendered_answer` and `claims` are generated
  independently with no code-enforced link — the claims-first shape is the
  *precursor* to this, not the finished form.
- **Architecture C: retrieve-then-generate — argued down.** Generating only from
  retrieved units moves retrieval recall onto the *correctness* path: a miss →
  model fills the gap from parametric knowledge → **fails dangerous**. The
  committed shape fails *safe* (miss → over-refuse). And retrieval doesn't even fix
  hallucination — 47–67% of queries the generator ignores top-ranked evidence
  anyway. Likely graduation is a long-content pre-prune feeding the verifier, not a
  replacement.
- **Retrieval as a live arm — demoted to diagnostic.** Of 107 real questions, **0**
  asked for a specific value (all conceptual); retrieval's advantage cell
  (distractor-heavy multi-section lookup) is out of regime for a conceptual-learning
  tool, and 87/103 gold items are single-asset docs, so the gold can't decide it
  anyway. "Verify-all" (entail each claim against every unit) is the lazy-correct
  default for short content — structurally zero recall-miss.

## Rejected on evidence (already tested, not just argued)

- **Composition-license gate for derived claims** (Arm C of the 2026-07-17
  frozen-claim race). Hypothesis: whole-claim entailment waves compositional leaps
  through, so decompose + a separate composition gate. **Killed** — Arm A (entail
  each claim against the raw source lines) already rejects leaps at the core-entail
  step and won 13/15 with 0 leak / 0 over-refusal; Arm C earned nothing and added a
  leak + instability. Arm B (entail against kp's atomic claim store) **failed on
  extraction quality** — it over-refuses when kp's extraction dropped a supporting
  claim. So among derived-claim strategies, verify-against-raw-source is the
  validated one; the composition gate and the kp-claim-store variant are rejected.
- **Lexical verifier as anything load-bearing** — see the retired lifecycle above.
