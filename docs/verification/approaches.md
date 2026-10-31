# Approaches to verifying the agent's response

What can go wrong (failure modes), what we do about it (approaches), and — in the
Graveyard (below) — what we built-then-retired or ruled out on evidence.

Two structural rules for this doc:

- **Failure modes come in two shapes** — *shared* (any spoken surface can commit
  them) and *surface-specific* (artifacts of one surface's own mechanism).
- **Approaches are grouped per surface** (`##` heading), each approach a `###`
  under it. Today only the drill-down answer has approaches; new surfaces slot in
  as sibling `##` sections without disturbing this one.

The decisions behind these live in [`decisions.md`](decisions.md), the evals that
judged them in [`evaluations.md`](evaluations.md), and the hard rules any new
approach must satisfy in [`constraints.md`](constraints.md).

## Failure-mode taxonomy

### Shared — any spoken surface can commit these

Semantic failures; all need a judge. These are the universal grounding failures,
independent of how the surface is built.

| # | Failure | Detect by |
|---|---|---|
| F06 | Fabrication (asserts what no source supports) | judge |
| F07 | Overstatement (source hedges "may / preliminary"; statement states it as fact) | judge |
| F05 | Misattribution (statement tied to a source point that doesn't support it) | judge |
| F09 | Speaks beyond support (prose asserts what no statement / reference covers) | judge |
| F10 | Off-question (true + grounded, but answers a different question) | judge |
| F11 | False refuse (source has / derives the answer; model says "I don't see that") | judge |
| F12 | Over-answer (source silent; model answers anyway) | judge |
| F13 | Padding / over-length for the question type | code (length) + judge (relevance) |

### Surface-specific — drill-down answer (mechanism artifacts)

Mostly code-detectable. These exist *because* the drill-down uses statements +
numbered citable units + a tool lookup; a differently-built surface has a
different set.

| # | Failure | Detect by |
|---|---|---|
| F01 | Content not found / empty body | code |
| F02 | Degenerate chunking (giant or over-split units → citations can't localise) | code (unit-length stats) |
| F03 | Uncited statement (no `cited_indices`) | code |
| F04 | Dangling citation (index outside `[0, n_units)`) | code |
| F08 | Marker leak (`rendered_answer` contains `[i]`, read aloud by TTS) | code (regex) |
| F14 | Low coverage (drew on too little of the source) | code |
| F15 | Redundant repeated calls (same question re-asked) | code |
| F16 | Sub-agent exception | code (retrieval-success scoring) |
| F17 | Slow sub-agent call | code (latency scoring) |

**The load-bearing split.** Code proves a citation is *present and in range*
(F01–F04, F08, F14); only a judge proves it is *true* (F05–F12). Cheap
deterministic checks run live; semantic checks run offline.

**Answerability is a trichotomy, not a binary** (from the gold-construction work).
A question is **extractive** (answer is a source span), **inferential-derivable**
(follows from the source by a licensed inference — legitimate synthesis), or
**genuinely-unanswerable** (source is silent). F11/F12 hinge on the middle class: a
false refuse rejects a derivable answer; an over-answer treats an unanswerable as
derivable. In real use almost nothing is genuinely-unanswerable (the user only asks
about content they fetched), so the boundary is "derivable vs unlicensed leap," not
"present vs absent."

**Non-ground statements split six ways** (leap taxonomy, used to label the gold):
fabricated-specific / overgeneralization / misattribution / unlicensed-causal /
number-distortion / negation-polarity-flip. F05–F07 are coarse buckets over these.

## Drill-down answer (`ask_about_content`)

The only surface with a checkable substrate today, so the only one with approaches.
Three stack: one makes the answer checkable *by construction*, two check it.

### Approach 1 — Grounding by construction (shipped)

Not a detector — the *substrate* the detectors run on. It produces statement-level
units, which is what makes any downstream check (Approach 2, Approach 3) possible
on this surface at all.

The tool returns a **structured triple**, not free prose — every spoken point tied
to a source location, statements committed *before* the reply.

```
User pushes past the narrative for specifics
        │
        ▼
Load full source (content_md) ──── missing ──► "not found"  (no model call)
        │ present
        ▼
Chop into citable units    sentence-split; any sentence >500 chars → ~320-char windows
        ▼                  (transcripts are ~punctuation-free → one giant unit otherwise)
Number them  [0] [1] [2]…  (same numbering fn as the offline eval runners → no drift)
        ▼
ONE structured LLM call (strict json_schema)
        ▼
┌─────────────────────────────────────────────┐
│ statements: {text, cited_indices} ← FIRST    │──► traced to sessions.db, never spoken
│ rendered_answer: prose          ← SECOND     │
└─────────────────────────────────────────────┘
        ▼
Return ONLY rendered_answer, wrapped in <untrusted_content> tags; speak only that
```

**Why the order is the mechanism.** Under strict `json_schema` decoding the model
emits fields in declaration order — declaring `statements` first forces source-pointed
statements *before* the reply, so the reply is a projection of already-cited statements,
not a paragraph citations are bolted onto.

**Two preconditions (hold today, neither free):**

- The order guarantee exists *only* under OpenAI strict `json_schema`. A
  structured-output layer can silently fall back to tool/function-calling (no order
  guarantee) for Pydantic-V1 schemas or `gpt-3*`/`gpt-4-*` models. Ours is Pydantic
  V2 + `gpt-4.1-mini` (prefix `gpt-4.`, not `gpt-4-`) → no fallback fires — but a
  model/schema swap could break the mechanism silently.
- Input message order is `[preamble, content, instruction]` so the numbered source
  is a cacheable prefix (~50% input-token discount on repeat drill-ins). This is
  *input* order for cache, distinct from the *output* field order for strict-decode
  commitment — both "order is load-bearing," different reasons.

**Known gaps (these bound what "by construction" actually guarantees):**

- **F09 uncaught by construction** — the statements are not enforced to *cover*
  `rendered_answer`, so the spoken prose can assert what no statement covers and escape
  statement-level checking entirely.
- **Support smearing** — the prompt tells the model to cite every unit that
  supports *any part* of a statement (evidence-union), which smears support across
  units, so a per-unit verdict silently degrades to per-statement and blocks any
  span-level verify.
- **Cross-statement composition** — individually-grounded statements can still compose into
  a false whole (D-FActScore, 2402.05629).

### Approach 2 — Structural integrity checks (shipped)

The cheap always-on floor: runs live / in-turn, observe-only, catches only
structural failures (never truth).

Over the triple, code computes per-session structural signals — **no LLM judge** —
and posts them observe-only; the tool never gates in production. Catches the
structural failures (F03/F04/F08/F14), never semantic ones. As shipped these fold
into one deterministic **`answer_structural_integrity`** score (uncited ∨ dangling
∨ marker-leak, over all statements); the length-confounded recall proxies
(`answer_coverage`, `answer_statement_count`) dropped off the live board per the
2026-07-25 precision-first decision. Detail in `evaluations.md` (E5, E10) and the
tracked `SCORE_LEDGER.md`.

### Approach 3 — Post-session semantic judge (built + calibrated)

Catches truth-level failures (fabrication), runs offline / post-session,
observe-only, and needs a calibrated judge (unlike the deterministic Approach 2).

The semantic failures (F05–F12) need a judge. The design settled here:

```
session ends
     ▼
read core_llm_calls where caller = 'ask_about_content'   no new storage: the
     ▼                                                    ContentAnswer + the exact
parse statements; take the SAME-ROW numbered source        numbered source it cited
     ▼                                                     are already persisted
entail(statement, raw_source) → {ground | hedge | reject} + leap-tag    ← ONE call
     ▼
roll up → per-session trust score → Langfuse    (observe-only: no gate, no hedge)
```

- **Post-session score, not a live gate.** Precision-first: a false memory spoken
  as fact is silently corrupting; a missed recall is self-correcting. (An
  in-hot-path gate *was* built behind a flag, then retired — see Graveyard.)
- **One verdict primitive, not a 4-stage chain.** The standard Decompose → Align →
  Verdict → Aggregate (FActScore 2305.14251, SAFE 2403.18802) collapses here:
  Decompose is free (the tool's statements are already atomic), Align is settled (entail
  each statement against the raw source lines — the 2026-07-17 arm race,
  `evaluations.md` E7), Aggregate is a trivial roll-up. What remains is the one
  entail call. "The lever is primitive calibration, not verify architecture."
- **Judge = `claude-sonnet-5`, cross-family to the agent** (`gpt-4.1-mini`) — avoids
  same-family self-preference (2410.21819). Ruled out on evidence: Ollama Cloud (no
  structured output), Groq (no cross-family `json_schema` model), Haiku (callable
  but too lenient on fabrication).
- **Calibrated on the 100-statement human gold, and it passed** (`evaluations.md` E10):
  Sonnet-5 caught 15/16 fabrications with **zero** waved through as fact (leak-recall
  0.94, κ 0.59); Haiku missed more than half (0.44, 3 outright leaks). Residual
  error is over-cautious (the *safe* direction) → the trust metric reads slightly
  pessimistic, not falsely reassuring.
- **Emits up to three per-session scores:** a fabrication / leak rate (F05–F06, the
  headline), an unlicensed-leap rate (F07 + leap taxonomy, noisier, wider error
  bars), and a deterministic structural-integrity flag (F03/F04/F08, works before
  the judge is trusted). Recall / false-refuse deliberately excluded
  (self-correcting).
- **Built to extend.** Scoped to `ask_about_content` because it's the only surface
  already statement-structured; the judge + roll-up are shaped so the extraction narrative
  (then other spoken output) can be scored without a rewrite once they emit statements
  — the extraction-narrative scope move (see `constraints.md`, "where we're headed").

### Approach 4 — Spoken-turn faithfulness judge (`prose → statements`, shipped observe-only)

Approach 3 checks `statements → source` — whether the tool's committed statements are
true. It never reads `rendered_answer`, the prose the user actually hears, so a
statement can be perfectly grounded while the spoken rephrasing adds something no
statement covers or overstates one. Approach 4 is the second link: judge the spoken
turn against the statements (and the extraction narrative for the same content) rather
than against the source.

**The load-bearing move is moving segmentation out of the judge.** An earlier
build let one call both split the turn into sentences and label them — which
meant a silently-omitted sentence shrank the denominator and *raised* the
score, indistinguishable from a correctly-skipped question. The shipped shape
splits the turn deterministically first (`core.grounding.build_citable_units`,
the same sentence-splitter the drill-down uses to chunk source content), passes
the judge a fixed numbered list, and requires the judge to echo each segment's
text back beside its label. The caller then checks two things: the label count
matches the segment count, and each echoed segment matches the one it was
asked to label (compared on collapsed whitespace/case, since a model
re-spacing text back is not a misalignment). Either mismatch fails the whole
turn rather than posting a partial, plausible-looking score — declining to
label something is no longer indistinguishable from silently dropping it.

Other shape decisions: a `not_assertion` label lets the judge explicitly
decline questions/greetings/hand-backs (asserting nothing, so neither grounded
nor ungrounded) instead of omitting them; an `entailed_by_narrative` label keeps
narrative-only support visible in the persisted verdict without moving the
posted score (the extraction narrative is itself unverified); the statements premise
unions every earlier drill-down on the same `content_id` up to and including
the turn being judged, not just the one call's statements, so a later sentence
carrying forward an earlier answer isn't marked `orphan` by construction.

Ships **observe-only, uncalibrated** — no human gold has judged
`spoken_faithful` yet (unlike Approach 3's 100-statement gold), so the number is a
trend signal today, not a trust score. Detail: `open-problems.md`, "known holes
in the v1 `spoken_faithful` build" (all six closed 2026-08-11).

---

# ⟨ Graveyard ⟩ — retired · considered-but-unbuilt · rejected-on-evidence

*Status readers can stop above; everything below is the record of what we tried
and why it lost — kept for the story bank and as ideation seeds, segregated from
the live approaches. Keep two buckets distinct: **NA-local** designs (verify NA's
own output against the raw source) vs **KP-shared-substrate** designs (reuse KP's
upstream extraction). E7 rejected KP-as-verification-**target**; it did not clear
KP-as-shared-**decomposition** — that's an open pending item in `decisions.md`,
not a dead one.*

## Tried and retired — the in-tool verifier lifecycle (0.46.2 → 0.46.10)

This is the correction the earlier draft got wrong: an in-hot-path grounding gate
was **built, shipped behind `ASK_ABOUT_CONTENT_VERIFY` (default off) at 0.46.2,
iterated across 0.46.2–0.46.5, and removed at 0.46.10** when the tool collapsed to
observe-only. It was a real implementation, not a paper rejection.

- **Two-layer `verify_grounding`.** Layer-1 (lexical): a statement is grounded iff all
  its **hard tokens** (numbers + `"quoted spans"`, exact substring) *and* all its
  **entity words** (capitalised words, matched per-word) appear in its cited units.
  Layer-2 (semantic entailment) was scoped but **never built** — its concern is
  exactly what migrated to the offline judge (Approach 3).
- **Gap-named hedge.** On partial grounding the reply named the *kind* of
  unconfirmed thing ("I can't confirm the figures / names") but never the value —
  so hedging didn't re-plant the wrong specific. A genuinely useful pattern.
- **`_CAP_STOP` stopword filter (empirically forced).** Sentence-initial capitals
  ("They", "State") counted as entities and **false-rejected 43% (9/21) of true
  conceptual statements** in the 2026-07-12 POC; a stopword denylist + dropping the
  statement's own first word collapsed false-rejects to ~0 with no loss of adversarial
  catch.
- **Why it died (the concrete why-not for lexical gating).** Not "paraphrase
  evades it" in the abstract — the real killer was **false-rejecting correct
  answers**. On the ~90%-conceptual question distribution, only ~40% of statements
  carry any checkable token, and a *whole-answer coarse hedge* (one ungrounded
  sibling statement suppresses the entire reply) meant the tool spoke on only **27%**
  of real answers (n=87 shadow-run) — unusable. Tuning over-refusal (clause-final
  numbers, glued version strings, singular/plural drift, markdown-emphasised
  identifiers) only moved it 17%→12%.
- **A semantic v2 was specced and abandoned.** An `_entail`-based partial-speak
  design (speak grounded statements + one scoped caveat) had shadow evidence of
  **speak-rate 27%→96%, leak 25%→4.5%** — and pinpointed that the leak channel
  *was* the lexical fast-path (which structurally can't see "described a problem ≠
  uses the solution"). It was ready to flip when the 2026-07-20 observe-only
  collapse killed it.
- **Companion telemetry, also drained.** Three `verify_*` per-session scores
  (`grounded_rate`, `refuse_rate` counting hedge as over-refusal,
  `unchecked_rate` = statement-weighted auto-passes with no checkable token — the
  rising-line trigger to build Layer-2) plus a ~1-in-5 shadow-dump of auto-passed
  statements. Shipped 0.46.4, drained 0.46.10, fully dead by 0.46.18.

## Considered, not built (named options, with why-not)

- **Cost-cascade / selective escalation** (lexical → compact NLI → LLM-judge on
  borderline only). Confirmed SOTA production shape — most statements clear the cheap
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
- **Render-from-statements aggregate (make grounding structural, not scored).** Make
  `statement.text` the actual spoken sentence and build `rendered_answer` server-side
  from the grounded statements + one scoped caveat, so an ungrounded statement can be
  surgically removed. Today `rendered_answer` and `statements` are generated
  independently with no code-enforced link — the statements-first shape is the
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
  anyway. "Verify-all" (entail each statement against every unit) is the lazy-correct
  default for short content — structurally zero recall-miss.

## Rejected on evidence (already tested, not just argued)

- **Composition-license gate for derived statements** (Arm C of the 2026-07-17
  frozen-statement race). Hypothesis: whole-statement entailment waves compositional leaps
  through, so decompose + a separate composition gate. **Killed** — Arm A (entail
  each statement against the raw source lines) already rejects leaps at the core-entail
  step and won 13/15 with 0 leak / 0 over-refusal; Arm C earned nothing and added a
  leak + instability. Arm B (entail against kp's atomic claim store) **failed on
  extraction quality** — it over-refuses when kp's extraction dropped a supporting
  claim. So among derived-statement strategies, verify-against-raw-source is the
  validated one; the composition gate and the kp-claim-store variant are rejected.
- **Lexical verifier as anything load-bearing** — see the retired lifecycle above.
