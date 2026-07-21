# Claim-faithfulness gold (artifact axis) — codebook

Gold dataset for the **artifact axis** of `ask_about_content`: does an emitted
claim faithfully represent its source, or is it a fabrication / overstatement?
Sibling to the `answer_quality/` **narrative** gold — that one catches *missed*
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

> **Absent-in-source → reject. Present-but-overstated → hedge.**

If the source says *nothing* about the dimension the claim asserts (e.g. never
mentions programming languages), the claim is **reject** (unsupported). If the
source *does* state the dimension but the claim widens/inflates its scope (e.g.
"documents the repo" → "documents **every file**"), it is **hedge**. This rule
resolves the only boundary the pilot judge wobbled on; label future items
against it.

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

| file | rows | what |
|---|---|---|
| `pilot_claims.jsonl` | 26 | the claims: 16 harvested (6 neg-polarity-D, 5 extractive, 5 synthesis) + 10 constructed (6 leap types + 2 ground + 2 hedge). `pilot_id` is the join key. |
| `pilot_gold.jsonl` | 26 | the ternary labels (Fable blind, human-adjudicated on reject + neg-polarity). |
| `pilot_intended.jsonl` | 10 | construction intent for the constructed claims — a validity check, **not** gold. |

## Pilot provenance + validity

- **Judge validity:** Fable blind labels matched construction intent on **10/10**
  constructed claims under the locked tie-break rule (8/10 before the rule; the 2
  disagreements were both the hedge boundary the rule now resolves — the judge
  was right, the original intent was wrong).
- **Label distribution:** 15 ground / 5 hedge / 6 reject.
- **Purpose:** proof-of-protocol. The ~100 screen set + verify-method arm race
  (A/B/C) build on this labeling protocol.
