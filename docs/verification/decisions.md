# Verification — consolidated decisions

Locked and pending decisions bearing on how the agent's spoken output is kept
grounded. Aggregated from the **Knowledge OS — Decisions** Notion database
(workspace `notion-private`); each row keeps that DB's `Decided` date and
`Status`. When a decision here changes, update the Notion row first, then
reconcile this table.

Status vocabulary (from the DB): **Active** (in force), **Pending** (agreed in
principle, not yet enforced), **Reversed** (an earlier decision overturned —
row records the reversal), **Superseded**.

## Locked (Active)

| Decided | Decision | Why it matters for verification |
|---|---|---|
| 2026-05-29 | **`ask_about_content` sub-agent gets a shape rubric + anti-hallucination clause.** | First grounding guardrail on the drill-down answer — instructs the sub-agent to stay on the source and not invent. |
| 2026-07-13 | **Extraction grounding: cite-by-index + verify (not verbatim quote match).** | Establishes the cite-by-index contract (a claim points at numbered source units) over brittle verbatim-quote matching — the same substrate `ask_about_content` numbers its source with. |
| 2026-07-13 | **Verifier release gate split by direction — safety hard, quality report.** | If a verifier ever gates, it splits: a hard floor blocks the clear-fabrication (safety) case; the softer degradations are reported, not blocked. Prevents one strict gate on a noisy judge from suppressing good answers. |
| 2026-07-18 | **Topic Card is a lead toward verified retrieval, not an authoritative answer bank.** | The prepared summary card must route the agent *into* `ask_about_content` for specifics, not be spoken as the answer — keeps fresh claims on the verifiable path. |
| 2026-07-19 | **Drop the per-turn Topic Card system-message injection (and don't build the card-as-lead nudge).** | A card-ablation eval found the system-role card structurally out-ranks the tool-role source and *suppresses* verified retrieval (authority inversion). Removing it protects the grounded path. |
| 2026-07-20 | **Drop `ask_about_content`'s in-hot-path grounding gate — collapse to always-on observe-only.** *(Local ADR pending.)* | Retires a gate that was **actually built and shipped** behind `ASK_ABOUT_CONTENT_VERIFY` (default off) at 0.46.2, iterated 0.46.2–0.46.5, and removed at 0.46.10 — not a paper rejection. The lexical Layer-1 over-refused (spoke on only ~27% of real answers); the stronger semantic gate was deferred to the offline judge rather than run live on an uncalibrated primitive. This is why the current design is observe-only. |
| 2026-07-20 | **Simplify Langfuse per-session scores via an inclusion rubric.** | The framework that decides which verification signals earn a live tile vs go offline — drives the live/offline score split. Refined 2026-07-25 (plan-level, not yet a Notion row) to **precision-only live**: drop `answer_coverage` + `answer_claim_count`, keep uncited/dangling, build `leak_rate` offline. |
| 2026-07-21 | **Retire the lexical grounding-verifier eval package.** | The lexical verifier measures a mechanism decided against (grounding-by-construction + faithfulness golds replaced it); there is no in-tool verifier left for a baseline to race. **Execution pending** — `packages/eval/src/eval/grader_validation/verifier/` is still on disk; the decision is logged but the delete hasn't landed. |
| 2026-07-21 | **Ship the claims-first answer shape for `ask_about_content` (over answer-first).** | The load-bearing mechanism: claims committed before the spoken reply → grounding by construction. |

## Reversal on record

| Decided | Decision | Current state |
|---|---|---|
| 2026-07-20 | **`ask_about_content` answer architecture — the eval overturned the 3-call pipeline.** *(Status: Reversed; Local ADR `aac-answer-arch-2026-07-20`.)* | The earlier bet (ship a 3-call recall-max pipeline) was **reversed**: the gold eval showed it fabricated 5–7x more. Current outcome = ship the **constrained single call**. The live model is **`gpt-4.1-mini`** (config/models.yaml); the eval *recommended* a `gpt-5`-family upgrade but that is a **separate, not-yet-shipped follow-up** — do not cite gpt-5 as live. See `evaluations.md` E2. |

## Pending (agreed in principle, not yet enforced)

These are the working-edge decisions — the verifier method is not finalised. They
gate trusting an offline judge to score semantic faithfulness at scale.

- **Verifier alignment + verdict scale.** Verdict scale (binary vs
  ground / hedge / reject — ternary already frozen for the gold) and align paradigm.
  **Caveat from the 2026-07-17 root-cause screen (E8):** the align×verdict grid is
  *downstream of one uncalibrated `entail` primitive* wrong in both directions —
  "the lever is primitive calibration, not verify architecture." Calibrate the
  primitive before racing architectures.
- **Gold-set sufficiency.** Whether the claim-level faithfulness gold covers the
  adversarial cases (miscited-but-plausible, stripped hedges, manufactured "yes")
  well enough to certify a judge — resolved by a judge-vs-human agreement pass.
- **Observe-only vs live gate.** Whether any precision signal ever becomes a live
  gate. Blocked on the two above — no live gate on an un-calibrated judge; if
  added, it follows the 2026-07-13 safety-hard / quality-report split.
- **Derived / synthesis claims — the *strategy* is settled, calibration isn't.**
  The 2026-07-17 frozen-claim arm race (E7) resolved *what to entail against*:
  **verify each claim against the raw source lines** (Arm A: 13/15, 0 leak, 0
  over-refusal). The composition-license gate (Arm C) and the kp-atomic-claim-store
  (Arm B) are **rejected**. What stays open is the primitive calibration above, not
  the strategy.
- **Scope extension.** Whether to extend verification beyond `ask_about_content`
  to the other spoken paths — the **summary narrative** is the unguarded,
  most-heard surface. A 2026-07-25 cross-repo plan favours option C (per-thread
  `cited_indices` on the shipped threads-first shape) over a parallel claims-twin
  (verifies the wrong thing — prose drifts from the twin) or a full
  grounding-by-construction mirror (heaviest, gates first-audio); hard dependency
  is making the citable-unit chunker a shared cross-repo contract.
- **Retrieval vs verify-all (scoped down to diagnostic).** Whether to add a
  retrieval stage is **not a live arm**: 0 of 107 real questions asked for a
  specific value, and the gold can't decide it (87/103 items single-asset). If ever
  built it's a long-content pre-pruner, not a replacement (see `approaches.md`).

## How this table is maintained

The Notion **Knowledge OS — Decisions** DB is the source of truth (data-source
`36ed130d-6131-8005-93ac-000bc36ee250`; filter to Scope ∈ {`voice-agent`, `eval`,
`extraction`} and title/ADR mentioning grounding / verify / answer / claim /
citation). This file is a curated projection of the verification-relevant subset —
regenerate it after a decision lands rather than editing it in isolation.
