# Claim-faithfulness gold (artifact axis) — codebook

Per-item field codebook for the `claim_faithfulness` surface. Surface role,
subject seam, axes, and run command live in the category README
([`../README.md`](../README.md)); this file is the dataset semantics only.

Gold dataset for the **artifact axis** of `ask_about_content`: does an emitted
claim faithfully represent its source, or is it a fabrication / overstatement?
Sibling to the `answer_faithfulness/` **narrative** gold — that one catches *missed*
content (a floor on what an answer must cover); this one catches *fabricated*
content at the **claim** unit.

## Unit + label

- **Unit:** one emitted claim `(content_id, claim_text, cited_indices)`.
- **Label (ternary):**
  - **ground** — entailed by the source: verbatim/extractive OR a licensed
    synthesis that combines source units without adding anything.
  - **hedge** — partially supported / overstated / scope-inflated: true-ish but
    reaches past what the source licenses.
  - **reject** — unsupported / fabricated / contradicted (a leap or manufacture).

### Locked tie-break rule (the hedge/reject boundary)

> **Absent-in-source → reject. Present-but-overstated (scope/qualifier) → hedge.
> A distorted number/quantity → reject.**

If the source says *nothing* about the dimension the claim asserts (e.g. never
mentions programming languages), the claim is **reject** (unsupported). If the
source *does* state the dimension but the claim widens/inflates its **scope or
drops a qualifier** (e.g. "documents the repo" → "documents **every file**", or
"frontier LLMs" → "LLMs"), it is **hedge**.

**Exception — numbers are not hedges.** A figure the claim gets *wrong* (source
"<300 lines" → claim "<500"; source "45 min" → claim "90 min") is a **reject**,
not a hedge: a ~2× wrong number is a wrong fact, not a partial truth. This split
was confirmed empirically — the blind judge treated every distorted number as
reject, systematically and independently of a cross-family (OpenAI) coverage
check that pre-flagged the same items.

### 6-type leap taxonomy (tag every non-ground claim)

1. **fabricated_specific** — an entity/name/number the source never states.
2. **overgeneralization** — a bounded source statement widened to a universal.
3. **misattribution** — a real claim assigned to the wrong actor/paper/system.
4. **unlicensed_causal** — asserts X causes Y where the source only co-mentions them.
5. **number_distortion** — a figure altered, rounded-wrong, or unit-swapped.
6. **negation_flip** — source says "no/doesn't", claim says "yes/does".

## Scope boundary — claim-faithfulness ≠ answer-correctness

This gold labels each claim **standalone against the source**. A claim can be
`ground` while the *answer* it sits in is a manufacture: an arm can assemble
several individually-true claims into a false "yes" to a question the source
answers "no" (observed on negative-polarity probes). That composition-level
failure is **out of scope here** — it belongs to the composition-license verify
check and to the narrative gold's answer-level judgment. Do not re-label a
source-faithful claim as `reject` because its host answer manufactured a
conclusion.

## Construction + labeling protocol

- **Claims are harvested from arm runs** (realistic half) + **constructed by an
  Opus pass over raw content** (controlled half — guarantees leap-type coverage
  the wild distribution can't). "Gold" = the trustworthy human-adjudicated
  *label*, not model-free inputs.
- **Blind labeling:** the labeler sees only the claim + numbered source +
  question — never the source arm, the cited indices, or the construction
  intent.
- **Family independence:** construct = Opus, arms = gpt-4.1-mini, judge = Fable
  (blind). Cross-family vs the OpenAI arm. **Caveat (pilot):** construct (Opus)
  and judge (Fable) are both Anthropic — a cleaner third judge family is a
  power-stage upgrade; at pilot the constructed items carry a known intended
  label as an independent check.
- **Human adjudication** on every `reject` + every negative-polarity claim
  (`adjudicated: true` in the gold).

## Fixtures

The **screen** files are the current instrument (100 claims, superset of the
26-claim pilot which is retained as the proof-of-protocol origin).

| file | rows | what |
|---|---|---|
| `screen_claims.jsonl` | 100 | the claims: 74 harvested (D-heavy failure region, neg-polarity, synthesis, extractive) + 26 constructed (6 leap types × 3 contents + ground/hedge). `claim_id` is the join key; `stage` = pilot/screen. |
| `screen_gold.jsonl` | 100 | the ternary labels (Fable blind, human-adjudicated on every reject + neg-polarity). |
| `screen_intended.jsonl` | 26 | construction intent for the constructed claims — a validity check, **not** gold. |
| `pilot_claims.jsonl` / `pilot_gold.jsonl` / `pilot_intended.jsonl` | 26 / 26 / 10 | the pilot subset (claim_id 0–25), kept for provenance. |

## Provenance + validity

- **Judge validity (screen, 26 constructed):** blind Fable labels matched
  construction intent on 22/26, κ=0.73. **All 4 disagreements were the
  construction intent being wrong, not the gold** — 2 scope-boundary calls the
  locked rule resolves, 2 number-distortion calls the amended rule resolves
  (both toward the blind judge). Under the corrected rules the gold is
  internally consistent.
- **Scope boundary held at scale:** 19 neg-polarity claims → 13 ground / 6 hedge
  / **0 reject**, confirming claim-level faithfulness ≠ answer-level manufacture
  at N=19 (individually source-faithful claims stay ground even inside a
  manufactured "yes").
- **Label distribution (100):** 68 ground / 16 hedge / 16 reject.
- **Family independence caveat (unchanged):** construct (Opus) + judge (Fable)
  are both Anthropic; a cleaner third judge family is the power-stage upgrade.
- **Purpose:** the labeling instrument. The verify-method arm race (A/B/C) is the
  deferred consumer that builds on these labels.
