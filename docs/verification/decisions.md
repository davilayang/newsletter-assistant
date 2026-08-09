# Verification — consolidated decisions

Locked and pending decisions bearing on how the agent's spoken output is kept
grounded. Aggregated from the **Knowledge OS — Decisions** Notion database
(workspace `notion-private`); each row keeps that DB's `Decided` date and
`Status`. When a decision here changes, update the Notion row first, then
reconcile this table.

Status vocabulary (from the DB): **Active** (in force), **Pending** (agreed in
principle, not yet enforced), **Reversed** (an earlier decision overturned —
row records the reversal), **Superseded**.

## How this table is maintained

The Notion **Knowledge OS — Decisions** DB is the source of truth (data-source
`36ed130d-6131-8005-93ac-000bc36ee250`; filter to Scope ∈ {`voice-agent`, `eval`,
`extraction`} and title/ADR mentioning grounding / verify / answer / claim /
citation). This file is a curated projection of the verification-relevant subset —
regenerate it after a decision lands rather than editing it in isolation.

## Decision lineage

How the load-bearing calls evolved — the reversals and retirements are the story,
not noise. (Details in the tables below; evidence in `evaluations.md`.)

```
ANSWER ARCHITECTURE
  3-call recall-max pipeline ──reversed: eval showed 5–7× more fabrication──► constrained single call ✓ live

CITATION CONTRACT
  verbatim-quote match ──lost bake-off: fabrication-prone, fails on transcripts──► index-pointer [i] ✓ live

IN-TOOL VERIFIER (the hot-path gate)
  lexical gate, shipped 0.46.2 ──iterated 0.46.2–0.46.5──► retired 0.46.10 ──► observe-only
      (over-refused: spoke on only ~27% of real answers)                            │
                                                                                    ▼
                                                        semantic check moved OFF the hot path
                                                                                    │
                                                                                    ▼
                                          post-session LLM judge (claude-sonnet-5) ✓ calibrated
                                          (binary κ 0.716 / leak-recall 0.94)

TOPIC CARD
  per-turn system-message injection ──ablation: authority-inversion suppressed retrieval──► dropped (default off)
```

## Locked (Active)

| Decided | Decision | Why it matters for verification |
|---|---|---|
| 2026-05-29 | **`ask_about_content` sub-agent gets a shape rubric + anti-hallucination clause.** | First grounding guardrail on the drill-down answer — instructs the sub-agent to stay on the source and not invent. |
| 2026-07-13 | **Extraction grounding: cite-by-index + verify (not verbatim quote match).** | Establishes the cite-by-index contract (a claim points at numbered source units) over brittle verbatim-quote matching — the same substrate `ask_about_content` numbers its source with. |
| 2026-07-13 | **Verifier release gate split by direction — safety hard, quality report.** | If a verifier ever gates, it splits: a hard floor blocks the clear-fabrication (safety) case; the softer degradations are reported, not blocked. Prevents one strict gate on a noisy judge from suppressing good answers. |
| 2026-07-18 | **Topic Card is a lead toward verified retrieval, not an authoritative answer bank.** | The prepared summary card must route the agent *into* `ask_about_content` for specifics, not be spoken as the answer — keeps fresh claims on the verifiable path. |
| 2026-07-19 | **Drop the per-turn Topic Card system-message injection (and don't build the card-as-lead nudge).** | A card-ablation eval found the system-role card structurally out-ranks the tool-role source and *suppresses* verified retrieval (authority inversion). Removing it protects the grounded path. |
| 2026-07-20 | **Drop `ask_about_content`'s in-hot-path grounding gate — collapse to always-on observe-only.** *(Local ADR pending.)* | Retires a gate that was **actually built and shipped** behind `ASK_ABOUT_CONTENT_VERIFY` (default off) at 0.46.2, iterated 0.46.2–0.46.5, and removed at 0.46.10 — not a paper rejection. The lexical Layer-1 over-refused (spoke on only ~27% of real answers); the stronger semantic gate was deferred to the offline judge rather than run live on an uncalibrated primitive. This is why the current design is observe-only. |
| 2026-07-20 | **Simplify Langfuse per-session scores via an inclusion rubric.** | Decides which verification signals earn a live tile vs go offline. Refined 2026-07-25 (plan-level) to **precision-only live**: drop `answer_coverage` + `answer_claim_count`, keep uncited/dangling, `leak_rate` offline. **Partly superseded by the 2026-07-30 ship:** `leak_rate` shipped as the per-session `answer_fabrication_free` (not offline), uncited/dangling folded into `answer_structural_integrity`. |
| 2026-07-21 | **Retire the lexical grounding-verifier eval package.** | The lexical verifier measures a mechanism decided against (grounding-by-construction + faithfulness golds replaced it); there is no in-tool verifier left for a baseline to race. **Execution pending** — `packages/eval/src/eval/grader_validation/verifier/` is still on disk; the decision is logged but the delete hasn't landed. |
| 2026-07-21 | **Ship the claims-first answer shape for `ask_about_content` (over answer-first).** | The load-bearing mechanism: claims committed before the spoken reply → grounding by construction. |
| 2026-07-30 | **Semantic verification ships as a per-session post-hoc trust score, not a live gate.** | The judge runs after each session over its drill-down claims and posts an over-time trust metric (Langfuse). It never blocks/hedges a spoken answer — the in-hot-path gate is built but paused (no useful live signal). Precision-first: a false memory spoken as fact is silently corrupting; a missed recall self-corrects. |
| 2026-07-30 | **The judge is one verdict primitive, not a 4-stage chain.** | Decompose→Align→Verdict→Aggregate collapses: decompose is free (claims already atomic), align is settled (entail vs raw source, E7), aggregate is trivial. Only `entail(claim, raw_source) → {ground/hedge/reject}` + a per-session roll-up remain. Matches the "primitive calibration is the lever, not architecture" finding (E8). |
| 2026-07-30 | **Judge model = `claude-sonnet-5` (cross-family to the `gpt-4.1-mini` SUT).** | Cross-family avoids same-family self-preference. Cheaper judges ruled out on evidence: Ollama Cloud can't emit structured output (prose only) + capable models gated + ~39s/call; Groq has no cross-family `json_schema` model; Haiku too lenient on fabrication (leak-recall 0.44 vs gold). |
| 2026-07-30 | **Calibration gate cleared — the score is trusted.** | Sonnet-5 vs the 100-claim human gold: leak-recall 0.94 (15/16 fabrications caught), **zero** waved through as fact. The gate-governing number is **binary κ = 0.716** (reject-vs-rest, the boundary the score acts on); the ternary κ (0.59; 0.526 on the 2026-08-02 re-run) is noisy — deflated by 68% `ground` prevalence and the fuzzy `ground`↔`hedge` boundary — and its sub-0.6 value is not gate-moving. Residual error is the safe over-cautious direction. Haiku failed the same gate. Evidence `evaluations.md` E10. |
| 2026-07-30 | **Emit three per-session scores, precision-first (shipped).** | Shipped set: **`answer_fabrication_free`** (headline, 1 − reject-rate, F5–F6; suppressed below 0.8 judged-coverage), **`answer_judged_coverage`** (the guardrail — fraction of claims that got a verdict, so a partial judge outage is visible and can't inflate the headline), **`answer_structural_integrity`** (deterministic F3/F4/F8, over ALL claims, works pre-calibration). Recall/false-refuse excluded (self-correcting). The overstatement/`hedge` signal (F7 + leap taxonomy) is **deferred** — not emitted yet; revisit as the slot-2 decision. *Production emission wired (`evaluators/run.py::spawn_answer_verification`, daemon thread).* |

## Reversal on record

| Decided | Decision | Current state |
|---|---|---|
| 2026-07-20 | **`ask_about_content` answer architecture — the eval overturned the 3-call pipeline.** *(Status: Reversed; Local ADR `aac-answer-arch-2026-07-20`.)* | The earlier bet (ship a 3-call recall-max pipeline) was **reversed**: the gold eval showed it fabricated 5–7x more. Current outcome = ship the **constrained single call**. The live model is **`gpt-4.1-mini`** (config/models.yaml); the eval *recommended* a `gpt-5`-family upgrade but that is a **separate, not-yet-shipped follow-up** — do not cite gpt-5 as live. See `evaluations.md` E2. |

## Resolved (2026-07-30)

Four items that were pending are now decided (rows in the Locked table above):
**align + verdict scale** (raw-source entail, ternary — E7); **judge calibration**
(Sonnet-5 cleared the gold gate, E10); **observe-only vs live gate** (post-session
score, no live gate); **derived-claim strategy + calibration** (entail vs raw
source, now calibrated). The 2026-07-17 "primitive calibration is the lever" caveat
was discharged by escalating the *model* (Haiku→Sonnet-5), not by building a
verify-architecture grid.

## Pending (agreed in principle, not yet enforced)

- **Exact set of per-session scores.** The ≤3 slate (fabrication / unlicensed-leap
  / structural-integrity) is agreed in shape but not finalised against the
  taxonomy — e.g. whether slot 2 is overstatement vs off-question, whether
  marker-leak splits out. E10 showed the leap score has wider error bars than the
  fabrication score, which the final choice must account for.
- **Gold-set sufficiency for score 2.** The gold certified the fabrication judge
  (leak-recall 0.94); the leap/hedge axis is noisier (κ dragged by ground↔hedge
  confusion). Whether the gold covers the leap cases well enough to trust that
  score at scale is open.
- **Scope extension.** Whether to extend verification beyond `ask_about_content`
  to the other spoken paths — the **summary narrative** is the unguarded,
  most-heard surface. A 2026-07-25 cross-repo plan favours **option C: per-thread
  `cited_indices` on the shipped threads-first summary** — itself a *lightweight*
  grounding-by-construction (each thread cites its source before it's spoken).
  Rejected alternatives: a parallel **claims-twin** (verifies the wrong thing —
  the spoken prose drifts from the twin), and a **full claims-structure mirror of
  the drill-down** on the summary path (heaviest — computing a whole `ContentAnswer`
  would gate first-audio). Hard dependency: making the citable-unit chunker a shared
  cross-repo contract.
- **Retrieval vs verify-all (scoped down to diagnostic).** Whether to add a
  retrieval stage is **not a live arm**: 0 of 107 real questions asked for a
  specific value, and the gold can't decide it (87/103 items single-asset). If ever
  built it's a long-content pre-pruner, not a replacement (see `approaches.md`).
- **KP as single-writer of a shared source-claim _decomposition_ — distinct from
  the already-rejected "KP claims as verification _target_."** E7 killed using
  KP's atomic claim store as the entailment *reference* (it over-refuses whenever
  KP's extraction dropped a supporting claim — inheriting KP's misses). It did
  **not** settle the different question of whether KP should emit a canonical
  source-claim *decomposition* that NA cites into — grounding-by-construction on a
  shared upstream substrate, which is what framing §7's single-writer extraction
  calls for. Open, and hard-gated on KP extraction quality being *proven* first;
  it is a future architecture move, not an immediate verification dependency.
