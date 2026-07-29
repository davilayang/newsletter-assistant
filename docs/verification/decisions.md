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
| 2026-07-20 | **Drop `ask_about_content`'s in-hot-path grounding gate — collapse to always-on observe-only.** *(Local ADR pending.)* | The tool no longer refuses/hedges live; it always answers and posts scores after the fact. The reason the current design is observe-only, not enforced. |
| 2026-07-20 | **Simplify Langfuse per-session scores via an inclusion rubric.** | The framework that decides which verification signals earn a live tile vs go offline — drives the live/offline score split. |
| 2026-07-21 | **Ship the claims-first answer shape for `ask_about_content` (over answer-first).** | The load-bearing mechanism: claims committed before the spoken reply → grounding by construction. |

## Reversal on record

| Decided | Decision | Current state |
|---|---|---|
| 2026-07-20 | **`ask_about_content` answer architecture — the eval overturned the 3-call pipeline.** *(Status: Reversed; Local ADR `aac-answer-arch-2026-07-20`.)* | The earlier bet (ship a 3-call recall-max pipeline) was **reversed**: the gold eval showed it fabricated 5–7x more. Current outcome = ship the **constrained single call**, with a model upgrade to `gpt-5-minimal`. See `evaluations.md`. |

## Pending (agreed in principle, not yet enforced)

These are the working-edge decisions — the verifier method is not finalised. They
gate trusting an offline judge to score semantic faithfulness at scale.

- **Verifier alignment + verdict scale.** How the judge aligns a claim to its
  cited units (cited-only vs whole-source) and its verdict scale (binary vs
  ground / hedge / reject). To be decided empirically by an align×verdict
  ablation against a human-labelled gold.
- **Gold-set sufficiency.** Whether the claim-level faithfulness gold covers the
  adversarial cases (miscited-but-plausible, stripped hedges, manufactured "yes")
  well enough to certify a judge — resolved by a judge-vs-human agreement pass.
- **Observe-only vs live gate.** Whether any precision signal ever becomes a live
  gate. Blocked on the two above — no live gate on an un-calibrated judge; if
  added, it follows the 2026-07-13 safety-hard / quality-report split.
- **Derived / synthesis claims.** How to verify a claim the source doesn't state
  verbatim (legitimate synthesis vs plausible leap). Design-level only, downstream
  of the above.
- **Scope extension.** Whether to extend verification beyond `ask_about_content`
  to the other spoken paths (summary narrative, recall lanes, free turns), which
  are unguarded today.

## How this table is maintained

The Notion **Knowledge OS — Decisions** DB is the source of truth (data-source
`36ed130d-6131-8005-93ac-000bc36ee250`; filter to Scope ∈ {`voice-agent`, `eval`,
`extraction`} and title/ADR mentioning grounding / verify / answer / claim /
citation). This file is a curated projection of the verification-relevant subset —
regenerate it after a decision lands rather than editing it in isolation.
