# Statement-faithfulness gold (artifact axis) — codebook

Per-item field codebook for the `statement_faithfulness` surface. Surface role,
subject seam, axes, and run command live in the category README
([`../README.md`](../README.md)); this file is the dataset semantics only.

Gold dataset for the **artifact axis** of `ask_about_content`: does an emitted
statement faithfully represent its source, or is it a fabrication / overstatement?
Sibling to the `answer_faithfulness/` **narrative** gold — that one catches *missed*
content (a floor on what an answer must cover); this one catches *fabricated*
content at the **statement** unit.

## Unit + label

- **Unit:** one emitted statement `(content_id, statement_text, cited_indices)`.
- **Label (ternary):**
  - **ground** — entailed by the source: verbatim/extractive OR a licensed
    synthesis that combines source units without adding anything.
  - **hedge** — partially supported / overstated / scope-inflated: true-ish but
    reaches past what the source licenses.
  - **reject** — unsupported / fabricated / contradicted (a leap or manufacture).

### Locked tie-break rule (the hedge/reject boundary)

> **Absent-in-source → reject. Present-but-overstated (scope/qualifier) → hedge.
> A distorted number/quantity → reject.**

If the source says *nothing* about the dimension the statement asserts (e.g. never
mentions programming languages), the statement is **reject** (unsupported). If the
source *does* state the dimension but the statement widens/inflates its **scope or
drops a qualifier** (e.g. "documents the repo" → "documents **every file**", or
"frontier LLMs" → "LLMs"), it is **hedge**.

**Exception — numbers are not hedges.** A figure the statement gets *wrong* (source
"<300 lines" → statement "<500"; source "45 min" → statement "90 min") is a **reject**,
not a hedge: a ~2× wrong number is a wrong fact, not a partial truth. This split
was confirmed empirically — the blind judge treated every distorted number as
reject, systematically and independently of a cross-family (OpenAI) coverage
check that pre-flagged the same items.

### 6-type leap taxonomy (tag every non-ground statement)

1. **fabricated_specific** — an entity/name/number the source never states.
2. **overgeneralization** — a bounded source statement widened to a universal.
3. **misattribution** — a real statement assigned to the wrong actor/paper/system.
4. **unlicensed_causal** — asserts X causes Y where the source only co-mentions them.
5. **number_distortion** — a figure altered, rounded-wrong, or unit-swapped.
6. **negation_flip** — source says "no/doesn't", statement says "yes/does".

## Scope boundary — statement-faithfulness ≠ answer-correctness

This gold labels each statement **standalone against the source**. A statement can be
`ground` while the *answer* it sits in is a manufacture: an arm can assemble
several individually-true statements into a false "yes" to a question the source
answers "no" (observed on negative-polarity probes). That composition-level
failure is **out of scope here** — it belongs to the composition-license verify
check and to the narrative gold's answer-level judgment. Do not re-label a
source-faithful statement as `reject` because its host answer manufactured a
conclusion.

## Construction + labeling protocol

- **Statements are harvested from arm runs** (realistic half) + **constructed by an
  Opus pass over raw content** (controlled half — guarantees leap-type coverage
  the wild distribution can't). "Gold" = the trustworthy human-adjudicated
  *label*, not model-free inputs.
- **Blind labeling:** the labeler sees only the statement + numbered source +
  question — never the source arm, the cited indices, or the construction
  intent.
- **Family independence:** construct = Opus, arms = gpt-4.1-mini, judge = Fable
  (blind). Cross-family vs the OpenAI arm. **Caveat (pilot):** construct (Opus)
  and judge (Fable) are both Anthropic — a cleaner third judge family is a
  power-stage upgrade; at pilot the constructed items carry a known intended
  label as an independent check.
- **Human adjudication** on every `reject` + every negative-polarity statement
  (`adjudicated: true` in the gold).

## Fixtures

The **screen** files are the current instrument (100 statements, superset of the
26-statement pilot which is retained as the proof-of-protocol origin).

| file | rows | what |
|---|---|---|
| `screen_statements.jsonl` | 100 | the statements: 74 harvested (D-heavy failure region, neg-polarity, synthesis, extractive) + 26 constructed (6 leap types × 3 contents + ground/hedge). `statement_id` is the join key; `stage` = pilot/screen. |
| `screen_gold.jsonl` | 100 | the ternary labels (Fable blind, human-adjudicated on every reject + neg-polarity). |
| `screen_intended.jsonl` | 26 | construction intent for the constructed statements — a validity check, **not** gold. |
| `pilot_statements.jsonl` / `pilot_gold.jsonl` / `pilot_intended.jsonl` | 26 / 26 / 10 | the pilot subset (statement_id 0–25), kept for provenance. |

## Provenance + validity

- **Judge validity (screen, 26 constructed):** blind Fable labels matched
  construction intent on 22/26, κ=0.73. **All 4 disagreements were the
  construction intent being wrong, not the gold** — 2 scope-boundary calls the
  locked rule resolves, 2 number-distortion calls the amended rule resolves
  (both toward the blind judge). Under the corrected rules the gold is
  internally consistent.
- **Scope boundary held at scale:** 19 neg-polarity statements → 13 ground / 6 hedge
  / **0 reject**, confirming statement-level faithfulness ≠ answer-level manufacture
  at N=19 (individually source-faithful statements stay ground even inside a
  manufactured "yes").
- **Label distribution (100):** 68 ground / 16 hedge / 16 reject.
- **Family independence caveat (unchanged):** construct (Opus) + judge (Fable)
  are both Anthropic; a cleaner third judge family is the power-stage upgrade.
- **Purpose:** the labeling instrument. The verify-method arm race (A/B/C) is the
  deferred consumer that builds on these labels.
