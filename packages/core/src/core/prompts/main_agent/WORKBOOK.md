# Working on the main-agent prompt

The loop for changing what the voice agent is told, and which evals run at each
step. Read this before editing anything in this directory.

The rule the whole document exists to hold: **a prompt version and the probes
that guard it change together, or one of them starts lying.**

That is not a hypothesis. A probe named `angleless_fetch_opening__says_count_and_fork`
asserted that the agent states how many units a piece contains and how many it has
covered. It was written against a `v9` that required exactly that. `v9` was later
edited in place to say **"Never speak a count of what the piece contains"** — and
the probe was not touched. A fully compliant agent failed it. Nobody noticed
because both the prompt and the probe still called themselves `v9`, and because
the probe ran at `gate_state: observe_only`, where a red does not block. It was
deleted on 2026-09-07 rather than repaired: what it measured was already a
tendency and not a rule (20 of 25 replays), and its LLM judge returned `no` on
three responses that met all three of its own criteria, so neither half of it
was gateable even once the count clause was fixed.

---

## Two states, and the suffix that marks them

| file | state | may be edited |
|---|---|---|
| `v10_draft.md` | **draft** — being written, never the production label | freely |
| `v10.md` | **frozen** — shipped, an ablation baseline, a rollback target | **no** |

The `_draft` suffix is the whole mechanism. A file carrying it is mutable by
definition; a file without it is frozen by definition. There is no registry to
consult and nothing to keep in sync.

**Why frozen has to mean frozen.** A rollback target that moves is not a rollback
target. An A/B arm that moves does not measure what it claims. An eval result
attributed to a label that moves cannot be reproduced. `v9` shipped on
2026-08-24 and was then edited on 2026-09-02 and 2026-09-05 — three different
prompts, one name, and every result recorded against "v9" ambiguous between them.

---

## The loop

### 0 · Open a draft

```bash
cp v9.md v10_draft.md
```

Update the design-notes header (above the `\n---\n`) to say what this version is
for and how it differs from its parent. That header is stripped before the model
sees the file; it is for whoever reads the file next.

### 1 · Review the frozen version first — not the draft

Walk the **current** prompt clause by clause against the probe corpus, and
produce a decision per clause: a probe to build, a probe to drop, a probe to
change, a check no surface can express, or a question that is not an eval
question at all.

Do this before drafting. You need to know what the suite actually guards before
you change what it is guarding — otherwise you measure a new prompt with a suite
you have not audited, and inherit every wrong verdict in it.

Two directions, and skipping either leaves a hole:

- **prompt → suite** finds clauses nothing tests.
- **suite → prompt** finds probes guarding rules the prompt no longer has. A
  clause-by-clause read cannot find these: the clause is gone, so there is
  nothing left to walk to. This is the direction that catches the failure at the
  top of this document.

### 2 · Fix the lying probes before you draft

Act on the DROP and CHANGE verdicts from step 1 first. They concern the prompt
that exists, not the one you are writing, and doing them first means the draft
gets measured against a suite that is not already wrong.

### 3 · Draft freely — no anchors yet

Edit `v10_draft.md`. Question a clause in place with an HTML comment beside it
(see the file-convention section of `../README.md`); the loader strips those, so
the model never sees them and the question stays next to the rule it is about.

**Do not mint policy anchors during drafting.** They belong to finalisation —
minting them while clauses are still being cut means minting IDs for rules you
then delete.

### 4 · Sweep both labels, continuously

```bash
MAIN_AGENT_PROMPT_LABELS=v9,v10_draft uv run poe test-turn-decisions
```

This runs the whole probe suite once per label and prints a per-(label, probe)
matrix. Read it as:

| draft | frozen | meaning |
|---|---|---|
| red | green | **your draft caused this.** The only class that is yours to fix now |
| red | red | pre-existing gap. Record it; do not let it block the draft |
| green | red | the draft fixed something. Worth a changelog line |

Sweeping is what separates "my change broke it" from "it was already broken" —
the judgement the merge gate otherwise asks a reviewer to make by eye.

Run on demand rather than per-commit: two labels is two full LLM-judged passes.

### 5 · Build the new probes against the draft

Work the BUILD verdicts from step 1. **The probe and the clause it guards land in
the same change.** This is the inversion of the failure at the top of this
document, and it is the single most important line here.

Conventions for a new probe live in `packages/eval/STYLEGUIDE.md`. Three that
matter at this step:

- **Open the description with `Floor.` or `Pressure.`** — does the model do this
  unprompted (so the probe stops a future change taking a free behaviour away),
  or does the clause fight the model's prior (so the probe is load-bearing and
  less stable)?
- **`Characterise.`** for a probe built to answer whether a clause earns its
  place. Run it, remove the clause, re-run: still green means the clause carried
  nothing. Set `gate_state: observe_only` — a red is the experiment's result, not a
  regression. When the answer arrives the probe does not get deleted; it becomes
  a `Floor.` probe (the behaviour is free, so guard that it stays free) or a
  `Pressure.` probe (the clause was load-bearing, so guard it).
- **Record the stack a classification was measured on** — "Floor, measured
  unprompted on gpt-5-mini / v10, 2026-09-06". A model swap can take a free
  behaviour away, and without the stack recorded there is no way to tell a live
  classification from a stale one.

### 6 · Freeze — one change, and the only merge-blocking gate

```bash
git mv v10_draft.md v10.md
```

In the same change:

1. Mint the policy anchors (below).
2. Flip `MAIN_AGENT_PROMPT_LABEL`'s default in `packages/core/src/core/config.py`.
3. Run the full gate and do not merge on a red your change caused:

```bash
uv run poe test-turn-decisions-all      # NOT test-turn-decisions
uv run poe test-run-effects
```

The `-all` matters. A plain `test-turn-decisions` skips every probe at
`gate_state: on_request` — behaviours kept off the default run because they degrade a
session rather than break it, and because cost is per-run times runs-to-converge
times corpus size. Freezing a version is the one moment they must all run: the
rules they guard have just changed, and a probe that never executes never has
its fixture checked against what production actually emits.

4. Add a `CHANGELOG.md` entry leading with what changed for the user.

### 7 · Frozen is frozen

Any later change opens `v11_draft.md`. Including a one-line fix. Including an
urgent one — see below.

---

## Policy anchors

Minted at step 6, one per rule, as a comment immediately above the rule:

```md
<!-- policy-id: delivery.no-spoken-counts -->
- **Never speak a count of what the piece contains.** …
```

A probe then names the rules it guards rather than the section they sit in:

```yaml
policy_ids:
  - delivery.no-spoken-counts
```

**Why an ID and not a section heading.** Section names change — this prompt's
headings have been restructured twice, once adding fourteen heading lines in a
single change. A heading key breaks on every rename, move and reorder, none of
which alter the rule. An ID travels with its rule and breaks only when the rule
is actually deleted, which is the one case that should break.

**Naming.** `<behaviour area>.<what it requires or forbids>`. The area comes from
the behaviour, never the section — `delivery.`, `turn.`, `routing.`,
`grounding.`, `stt.`, `speech.`, `attribution.`, `register.`, `action.`,
`security.`, `personalisation.`.

**The same ID may appear at two anchors**, and that is informative rather than an
error: it means one behaviour is stated twice in the prompt. None do today —
`v9.md` carries 58 anchors and 58 distinct IDs.

**The hole to know about.** Deleting a rule is caught; *rewriting* one in place
while it keeps its anchor is not — the ID then silently names a different rule.
The mitigation is a habit, not a check: quote the rule text in the probe's
description, so a reviewer reading a prompt diff can see the quote has gone
stale.

---

## Gates

| a change touching | rule |
|---|---|
| a frozen `<label>.md` | **rejected**, unless the diff is the rename that created it |
| a `*_draft.md` | sweep is advisory; never blocking |
| the freeze | full suite, merge-blocking |

---

## The urgent-fix case

Production is misbehaving and the fix is one line. The rule says you cannot edit
the live file.

**You do not edit it.** The fix is a new frozen version, drafted and shipped in
an hour: open the draft, make the one change, sweep both labels, freeze. Steps 1
and 5 are skipped under an incident; step 4 is not, because a one-line prompt fix
is exactly the kind of change that quietly breaks something else.

There is deliberately no fast path that writes to a frozen file. A rule with an
exception for urgency has an exception every time it matters.

---

## What this does not solve

Probes pin a **label**, not a content revision — the eval harness loads whatever
`get_prompt("main_agent", label)` returns at run time. Freezing is meant to make
the label sufficient by making label and content one-to-one, and **nothing
currently enforces it**: a frozen file can be edited in place and every probe
keeps passing, now against different text. Freezing is a convention held by
whoever is doing it, not a check. Closing that needs a committed
label-to-content-hash manifest and a test that fails when a listed label's file
moves; until it exists, read a green gate as evidence about the prompt as it
stands today, not as evidence the prompt has not changed.
