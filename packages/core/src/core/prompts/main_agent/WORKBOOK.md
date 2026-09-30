# Working on the main-agent prompt

Which evals run at each step of changing what the voice agent is told. Read this
before editing anything in this directory.

The versioning discipline itself — draft versus frozen, why a frozen file is
never edited, what freezing does and does not buy — is generic and lives in
[`../README.md`](../README.md) under *Versioning a prompt*. This file is only
what `main_agent` adds on top of it, which is the part nothing else in the repo
has: a probe corpus that has to move with the prompt.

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

## The loop

### 0 · Open a draft

```bash
cp v9.md v10_draft.md
```

Update the design-notes header (above the `\n---\n`) to say what this version is
for and how it differs from its parent. That header is stripped before the model
sees the file; it is for whoever reads the file next.

### 1 · Audit the frozen version first — not the draft

Walk the **current** prompt clause by clause against the probe corpus, and
produce a decision per clause: a probe to build, a probe to drop, a probe to
change, a check no surface can express, or a question that is not an eval
question at all.

Do this before drafting. You need to know what the suite actually guards before
you change what it is guarding — otherwise you measure a new prompt with a suite
you have not audited, and inherit every wrong verdict in it.

Two directions, and skipping either leaves a hole:

- **prompt → suite** finds clauses nothing tests. Start from the rules anchored
  in the file (below) — but read the whole prompt, because an anchor's captured
  text runs to the *next* anchor and can swallow several behaviours, and
  unanchored prose exists.
- **suite → prompt** finds probes guarding rules the prompt no longer has. A
  clause-by-clause read cannot find these: the clause is gone, so there is
  nothing left to walk to. This is the direction that catches the failure at the
  top of this document, and it is not covered by the ledger — that file is
  rendered by iterating the prompt's *current* rules, so a probe naming an id
  the prompt dropped produces no row at all. Walk the fixtures' `policy_ids`.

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

### 5 · Build the probes step 1 asked for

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

### 6 · Audit the draft against its parent

Step 1 audited the prompt you started from, so its verdicts only cover
behaviours that already existed. A clause invented at step 3 has no verdict at
all, and would otherwise reach production unguarded without anyone deciding
that.

Diff the draft against its parent. For every clause the draft **adds or
rewrites**, either name the probe that would redden if the agent violated it, or
record it as knowingly unguarded. Rewrites matter as much as additions: a rule
edited in place keeps its anchor, so nothing downstream registers that what the
id names has changed.

### 7 · Freeze — one change, and the only merge-blocking gate

```bash
git mv v10_draft.md v10.md
```

In the same change:

1. Mint the policy anchors (below).
2. Flip the default of `main_agent_prompt_label` in
   `packages/core/src/core/config.py`.
3. **Regenerate the ledger.** Nothing else names the prompt file: both readers
   of the `policy_id` anchors — `merge_gates/ledger.py` and
   `tests/eval/test_policy_id_wiring.py` — resolve it through
   `core.prompts.prompt_path("main_agent", "current")`, so step 2 moves them.
   Until 0.54.0 each hardcoded a filename, and flipping the default left the
   ledger rendering the *old* version's rules and the wiring test checking the
   old version's ids — both green, both describing a prompt no longer in
   production.

   ```bash
   uv run poe ledger
   ```

4. Run the full gate and do not merge on a red your change caused:

   ```bash
   uv run poe test-turn-decisions-all      # NOT test-turn-decisions
   uv run poe test-run-effects
   ```

   The `-all` matters. A plain `test-turn-decisions` skips every probe at
   `gate_state: on_request` — behaviours kept off the default run because they
   degrade a session rather than break it, and because cost is per-run times
   runs-to-converge times corpus size. Freezing a version is the one moment they
   must all run: the rules they guard have just changed, and a probe that never
   executes never has its fixture checked against what production actually emits.

5. Add a `CHANGELOG.md` entry leading with what changed for the user.

---

## Policy anchors

Minted at step 7, one per rule, as a comment immediately above the rule:

```md
<!-- policy_id: delivery.no_spoken_counts -->
- **Never speak a count of what the piece contains.** …
```

`policy_id`, underscore — `ledger.py`'s parser matches `policy_id: ([a-z_.]+)`,
so a hyphen anywhere in the key or the id mints an anchor nothing can see.

A probe then names the rules it guards rather than the section they sit in:

```yaml
policy_ids:
  - delivery.no_spoken_counts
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
`v10.md` carries 58 anchors and 58 distinct IDs.

**Two holes to know about.**

Deleting a rule is caught; *rewriting* one in place while it keeps its anchor is
not — the ID then silently names a different rule. Step 6 is the mitigation for a
draft; for a frozen file the habit is to quote the rule text in the probe's
description, so a reviewer reading a prompt diff can see the quote has gone
stale.

And an anchor marks where a rule *starts*, never where it ends: the ledger
captures text from one anchor to the next, so a rule followed by unanchored prose
absorbs it — `grounding.no_web_access_claim` currently carries an entire section
heading and three tool descriptions in its captured text. Anchors are an
inventory of rule identities, not a segmentation of behaviours. Read the prompt.

---

## Gates

| a change touching | rule |
|---|---|
| a frozen `<label>.md` | **rejected**, unless the diff is the rename that created it |
| a `*_draft.md`, while iterating locally | sweep is advisory; never blocking |
| a pull request that lands a draft file | `CLAUDE.md`'s prompt-change gate applies — it covers `main_agent/*`, draft files included |
| the freeze | full suite, merge-blocking |

The middle two are not in tension: the two-label sweep at step 4 is an iteration
tool you run when it is worth the cost, and nothing blocks on it. What blocks is
merging, and a PR carrying a new file under `main_agent/` is a prompt-change PR
like any other.

---

## Under an incident

Production is misbehaving and the fix is one line. `../README.md` has the rule —
you do not edit the frozen file, you ship the next one — and for `main_agent`
that compresses to: open the draft, make the one change, **sweep both labels**,
freeze.

Steps 1 and 5 are the ones that go: they audit a corpus against the prompt you
are not changing, and that work keeps. Step 4 does not go. A one-line prompt fix
is exactly the kind of change that quietly breaks something else, and the sweep
is the only thing that would tell you.
