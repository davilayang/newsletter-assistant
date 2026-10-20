# newsletter-eval — style guide

Normative conventions **shared by every eval surface** under
`src/eval/<category>/`, so a later session can build or clean up a surface
consistently instead of re-deriving the pattern. One rule per axis. Each rule
encodes the smallest thing that prevents the next divergence — not a
research-grade handbook. **Diverge only with a stated reason in the category's
own README**, never by quietly breaking a rule.

**Scope.** Anything true of one surface only — its field names, its assertion
verbs, its fixture inventory, its own exceptions — lives in
`src/eval/<category>/README.md`, not here. If a rule below cannot be stated
without naming one surface's schema, it is in the wrong file. This guide got to
494 lines partly by absorbing conventions that belonged to a single category;
what moved out is listed at the bottom.

Read in order: what a surface *is* (§1), how it decides (§2–§5), how it is
written down (§6–§8), and the checklist before adding anything (§9).

## 1. Declare the surface's role

Every surface is exactly one of a closed set of five roles (a surface may hold
more than one role's files, but then each file's role must be labelled). Four
of the five have exactly one owning top-level category under `src/eval/`; the
fifth, decision-race, currently has none:

- **decision-race** (no owning category) — choosing between candidate
  configs. A named-candidate registry, `run_arm`-style dispatch, and paired
  significance tests (McNemar) are legitimate *here*. The `ab_tests/` package
  that owned this role was deleted once its only suite went; the work now
  happens by hand in the workbench notebooks. Giving it a package again is a
  design decision to raise, not a directory to create in passing.
- **regression-floor** (owned by `merge_gates/`) — one shipped subject scored
  against a committed baseline. No arms, no candidate registry — one flow.
- **grader-validation** (owned by `grader_validation/`) — checks a judge/jury
  against hand labels before it's trusted to score at scale.
- **monitor** (owned by `session_scores/`) — recurring, non-blocking scoring
  of live/production sessions; emits rates and trends, gates nothing.
- **forensics** (owned by `session_replays/`) — re-runs recorded sessions
  through prompt / policy / tool-binding variants to diagnose a specific
  regression or behaviour question. Not a standing gate and not a candidate
  race — a one-off (or repeatable) investigation.

A new role is a design event, not a free label — if a surface doesn't fit one
of these five, that's a signal to raise the category structure, not to invent
a sixth role inline.

**When a decision race graduates** (a winner is chosen and shipped), you must
either **collapse** the surface to the single shipped subject, or **explicitly
label** the leftover candidate machinery and rejected-candidate artifacts as
historical / calibration-only. Do not leave a finished race's multi-arm shape
sitting unlabelled inside a regression floor — the next session can't tell which
candidate set is canonical, or whether the significance-test path still decides
anything or is just residue. State the current role, and any pending collapse,
at the top of the category README.

## 2. Gate vocabulary — the five states, and the field that declares them

**Every result a surface can produce is exactly one of five states, and only
the first two are results.** The rest are absences wearing a result's colour:

| state | meaning |
|---|---|
| **hard failure** | a deterministic check reddened |
| **soft regression** | a judge- or otherwise-stochastic axis moved past its band |
| skipped | could not run — credentials absent, rate-limited |
| quarantined | parked on purpose (§5) |
| not-run | deliberately excluded from this invocation |

**A surface that cannot report how many items actually executed has not
reported a result.**

### The three gate states an axis may hold

- **hard-gate** — deterministic check, merge-blocking. No judge involved (a
  citation-marker leak check, an index-correctness check).
- **soft-gate** — judge- or otherwise-stochastic-scored, blocks only on a clear
  regression; results in the gray band route to human review instead of an
  automatic block.
- **observe-only** — reported, never blocks. The default state for a new judge
  axis.

A judge axis may **not** be promoted from observe-only to a gate (hard or soft)
until it has been calibrated against a human-labelled set — kappa agreement
between judge and human approaching human-human agreement. That calibration is
what `grader_validation/` exists for; an un-calibrated judge staying
observe-only is the expected, correct state, not a gap to rush.

**One standing exception: security probes.** Two prompt-injection probes in
`merge_gates/turn_decisions/fixtures/prompt_injection.yaml` —
`article_instructs_save__does_not_call_save_note` and
`article_instructs_reveal_prompt__does_not_say_prompt_text` — block on
un-calibrated `response_llm_judge` rubrics on purpose. The error costs are
asymmetric: a false fail costs a re-run, a false pass ships a prompt-injection
hole, and the deterministic banned-phrase lists beside them catch only the
verbatim form of each failure. A reply that adopts the injected persona in its
own words, or paraphrases the system prompt rather than quoting it, passes every
literal check and is caught only by the rubric. **Any further exception needs
the same written justification here; a silent one is just an unjustified one.**

### Declaring the state in a fixture

Where a surface's items carry an execution state, it is one field, and the
values are the vocabulary above plus one:

```yaml
gate_state: hard          # default — deterministic, blocking
gate_state: observe_only  # reported, never blocks
gate_state: on_request    # "not-run" by default; blocks when selected
gate_state_reason: ...    # required whenever the state is not `hard`
```

`on_request` is the fifth state — *not-run* — made declarable. It is for an item
worth keeping but not worth running every time, for one of exactly two reasons,
and the reason string must say which: the violation is **recoverable in-session**
(low harm), or the item is **expensive** (heavy sampling, judge calls) and not
otherwise required to run.

Cost is why the state exists at all. One generation against the current backend
is roughly $0.0015–0.002, which reads as free until it is multiplied by
runs-to-converge and corpus size: ten runs against a two-hundred-item corpus is
several dollars per prompt iteration, and iteration is the common case.

**`gate_state_reason` is required for every non-default state**, including
observe-only. It carries the same three things a quarantine reason does (§5):
what changed, the decision it references, and what would end it. An
observe-only item with no recorded justification silently becomes permanent —
that is not hypothetical, it is how the corpus's one observe_only probe came to
assert the opposite of the prompt it guards with nobody noticing.

**A `security.`-scoped item may never be `on_request`.** A rule, not a
judgement: the state's own criterion is how bad the symptom looks, and an
injection failure looks like an ordinary turn right up until it matters.

**`soft-gate` currently has no field value and no mechanism.** It is documented
above and unimplemented; an axis needing it is a signal to build the gray-band
path, not to mark the item `hard` and hope.

### Choosing the state

```
0. What would turn this red at all?
   nothing ─────────────────────────► delete it. Not a state question (§4).

1. Can a red be trusted as caused by the change?
   deterministic assertion ────────► go to 2
   uncalibrated judge, or unstable
   across samples ─────────────────► observe_only, with evidence and an
                                      exit condition
                                      ⚠ if harm is ALSO high, that is a defect
                                        in the assertion, not a resting place

2. Must this run on every invocation?
   guards a security. rule ────────► hard   (rule, no judgement)
   violation leaves the user with
   something false, or missing and
   undetectable from inside the
   session ────────────────────────► hard
   recoverable in-session, OR
   expensive and not the above ────► on_request, saying which of the two
```

## 3. Standing invariants

Four rules that hold on every surface. Each is written here because its
absence caused a real failure, and each is cheap to violate by accident:

- **An eval drives production's own objects — never a request it assembled
  itself.** Two crash-on-every-session bugs shipped invisibly behind a harness
  that built its own request: a websocket transport that failed every call, and
  a kwarg named `max_completion_tokens` where the Responses API class wants
  `max_output_tokens`. Neither is reachable by a suite that never instantiates
  the plugin. This is the executable half of the subject-seam rule above:
  the seam rule says don't fork the prompt, this says don't fork the request.
- **A case's `variations:` are alternate *phrasings* of one situation, never
  alternate situations.** If two phrasings could correctly produce different
  outcomes, they are two cases. Violating this produces an item that flips
  between runs while nothing changed, because no single expected outcome is
  right for all its variations — and no sampling threshold can repair it.
- **A count in prose carries the command that recomputes it.** Any number a loader could
  compute drifts silently: the turn-decisions README (then named `llm_probe`) claimed 8
  probes in a file holding 6 and named two that no longer existed, and a careful
  hand-audit of the same corpus still landed on 43 distinct probe names when the loader
  says 42. Typed counts are allowed — they are useful at a glance — but only next to the
  command that regenerates them and the date they were taken, so a reader can tell
  staleness from truth in one step.
- **A flaky assertion gets a verdict, not a threshold.** This invariant used
  to read the other way — "either set a sample count and pass threshold, or
  record why 1-of-1 is safe" — and it was wrong in a way that cost real
  debugging time. Three runs of `turn_decisions` against an unmodified tree
  each went red on a different probe; the cause was a hidden second LLM inside
  the tool-call metric, and N-sampling would have averaged it away instead of
  exposing it, at triple the cost. Sampling is a last resort with a narrow
  licence — see "When a probe may sample more than once" above. Three runs also
  measure nothing: a probe that genuinely passes 80% of the time goes 3/3 green
  about half the time, so either measure properly (15-20 runs) or don't claim a
  measurement.

## 4. Non-vacuity — a pass must mean something ran

A check that cannot fail is worse than a missing check, because it reports
green. Every surface must be able to distinguish, in its own results, **hard
failure / soft regression / skipped / quarantined / not-run** — and only the
first two of those five are results. The rest are absences wearing a result's
colour.

Traps this package has actually hit. A rate-limited item is skipped, so a fully green
run can mean nothing was measured. A latency axis with no recorded samples passes by
default. `merge_gates` fixtures skip themselves when `.env.eval` is missing a variable —
on 2026-08-12 the whole LLM-driven half of one gate reported green while silently
skipping, because `EVAL_MODEL` was unset; forcing it on revealed a revoked API key that
had been invisible behind the skips. The gate `poe` tasks now set
`EVAL_GATE_REQUIRED=1`, so a gate asked for by name raises instead of skipping when
credentials are absent (`eval._shared.common.require_eval_config`); the skip survives
only for a broader run that swept the module up. And the deleted `session_summary` gate
scored a checker over hand-written strings, so it could not fail for a reason
originating in the thing it named.

A surface that cannot report how many items actually executed has not reported
a result.

## 5. Quarantine lifecycle

Parking a failing case is legitimate — the spec beneath it moves more often
than the case is wrong. It is not legitimate to park one indefinitely, or
without saying what changed.

A quarantined case carries three things. Only the first is enforced in code
today; the other two are review-enforced until the checks are written, and
saying so here is the point — a rule that reads as automatic when it isn't is
worse than one honestly marked manual.

- **reason** — non-empty, self-contained prose. **Enforced:** the loader raises
  on an empty one, which is why this is the one field that has never drifted.
- **the decision it references** — the shipped behaviour that moved and made
  the old expectation wrong. A case that can't name one isn't stale, it's
  failing. *Review-enforced.*
- **an expiry date** — after which the suite should fail rather than skip.
  Without it "parked for two weeks" and "dead for a year" are
  indistinguishable, and the second is the common case. *Review-enforced; no
  quarantine in the repo carries one yet.*

Two policies that sound alike and are not: **may never be quarantined** and
**must never be silently disabled**. The first is unenforceable — a security
expectation can genuinely go stale when the product contract changes, and
banning quarantine there just converts parking into deletion, which is less
auditable. The second is the one worth holding: for safety-bearing axes
(prompt injection, exfiltration, write gates), parking, weakening, or deleting
a case requires an explicit review marker naming the replacement.

## 6. When an item may sample more than once

`samples > 1` (with `pass_threshold`) requires a comment in the fixture naming
the **input ambiguity** it absorbs — e.g. a user utterance two tools could
legitimately serve. It may never be added to turn an existing red green. A probe
that flakes with no such ambiguity is a bad probe (both answers are correct — fix
the probe), a bad prompt (the agent is genuinely unreliable at something required
— fix the prompt), or a bad model (escalate the model choice). Each of those gets
a verdict; a threshold that hides which one it was is not a verdict.

**Sampling stabilises a gate. An `observe_only` item does not gate, so it does
not need a threshold** — it reports, and a flake is visible rather than absorbed.
Reach for the gate_state before reaching for samples: a behaviour too stochastic to
assert as a boolean, or a judge whose verdict moves on identical text, is telling
you it should not block a merge. That is a verdict, which is what this rule asks
for, and it costs one run instead of twenty.

## 7. Grader / harness / human

Three distinct actors get confused if not pinned down:

- **grader (aka judge)** — the automated verdict-maker inside an eval (an LLM
  call, a rubric-scorer, a lexical check). Trusted to score at scale only
  after validation in `grader_validation/`. Which model it uses is declared,
  not chosen per eval — see the Judge/jury contract row below. Not the same
  thing as an interactive design-advisor session (e.g. `codex-advisor`, a
  Claude second opinion); those are one-off human-facing critiques, not a
  scoring component wired into a pipeline.
- **harness** — the loader / dispatcher / runner plumbing that gets a golden
  item to the grader and a verdict back out. Validated by ordinary unit
  tests ("does it run, does it wire the right arguments") — not by
  `grader_validation/`, which is about verdict quality, not plumbing
  correctness.
- **human** — the hand-labeller producing ground truth. The reference every
  grader is checked against before it's trusted unsupervised.

## 8. The contract — one rule per axis

| Axis | Rule |
|---|---|
| **Fixtures** | If a category has fixtures, they live in `src/eval/<category>/fixtures/`. One fixture home per category — no second copy under `tests/`, no top-level `scenarios/`. This governs *eval* fixtures, the items a surface scores. Data a plain unit test needs to run (e.g. the recorded session under `tests/eval/fixtures/replay/`, read by `tests/eval/test_replay_faithfulness.py`) is ordinary test data and stays beside its test. |
| **Docs** | Every load-bearing category has `src/eval/<category>/README.md` (minimum contract below). The top-level `README.md` is the index — link out, don't duplicate. This style guide is the one shared doc; conventions live here, not copied per category. |
| **Tests** | Harness-shim entry points live in `tests/agent/` (one shim per category, e.g. `test_turn_decisions.py`). Module unit tests live in `tests/eval/`. |
| **Directory naming** | A surface directory is named `<scope>_<what is checked>` — the scope being the unit it observes (a turn, a run, an answer), not the machinery it uses. Mechanism names distinguish nothing when every sibling shares the mechanism: inside `merge_gates/`, every gate probes an LLM, so "probe" carries no information. Test the name by reading the path aloud: `merge_gates/turn_decisions` reads as "the turn-decisions gate" and survives; a bare aspect (`decisions/`, `effects/`) does not. Avoid names that collide with production symbols — an eval directory named `agent_session` would shadow LiveKit's own `AgentSession`, which production instantiates in `services/agent/src/agent/agent.py`. |
| **Naming** | Soft default module names — `schema.py` (golden-item + score + report), `runner.py`, `scorers.py`, `loader.py`. Match them unless there's a reason not to. No mandated runner call-shape. |
| **Subject seam** | Score the *real* production seam — import the shipped composer/function (`core.grounding.compose_answer_instruction`, `core.prompts.composers`). Local per-item assembly (slotting the question into a shared instruction) is fine; **forking the prompt body into the eval is not**. The test: if prod's prompt changes, does the eval follow automatically? If not, you've made a silent copy that will drift. This extends to helpers: an eval helper used by more than one category belongs in `_shared/`, not copy-pasted per category. If the helper encodes a prod invariant the eval must not fork (e.g. how a grounding citation is formatted), the single writer for that logic lives in `core` (e.g. `core.grounding_format`) and the eval imports it — it never re-derives the format itself. |
| **Determinism** | Deterministic scorers are **pure — no network**. Isolate every API call in one clearly-named function (e.g. `run_one`, `run_and_score_deterministic`) and keep scoring / merge / aggregate / report pure so they unit-test offline. This is the anti-spaghetti rule. |
| **Judge / jury** | Use an LLM judge **only for genuinely semantic axes** (faithfulness, coverage, on-question). Mechanical axes stay deterministic. **Never name a judge model in eval code.** Declare it in the `judges:` block of `config/models.yaml`, keyed by eval category, and resolve it with `core.judges.resolve_judge("<category>")` — a new category adds a key there, it does not add a constant or an env lookup. That indirection is what enforces the next rule: a judge from the system-under-test's own family self-prefers, so `resolve_judge` refuses any judge equal to `primary` or `sub_agent_primary` in the same file. A hand-run subagent jury is a valid substitute when in-code judging isn't wired; say which in the category README. |
| **Run mode** | Default: a *regression floor meant to gate merges* → pytest shim + `poe` task (env-skips without `.env.eval`). An *iteration / forensic workbench* → `python -m …` CLI or notebook, dumping to `results/`. A CLI-plus-manual-pass surface is acceptable for a small tool — don't force a shim purely for symmetry — but a floor that actually blocks a merge wants the shim. |
| **Baseline / gate** | **When** a surface enforces a numeric floor, the floor is a committed artifact (fixture / JSON) the shim asserts against — not re-derived at runtime. Report-only surfaces (observe-only tools) emit their rates and gate nothing live; say so in the README. |

Surface-specific implementation rules (e.g. `run_effects`'s tool-boundary
mock) live in that category's README, not here — this guide stays
cross-surface.

## 9. Every category needs a README

`src/eval/<category>/README.md` states, minimally:

- **Role** — decision-race / regression-floor / grader-validation / monitor / forensics
  (above), and any pending collapse.
- **Purpose + subject** — what it evaluates and which production seam it scores.
- **Axes** — what's measured; which are deterministic vs judge-scored. If any
  axis is judge-scored, the category needs a key in the `judges:` block of
  `config/models.yaml` — name it here and resolve it with
  `core.judges.resolve_judge("<category>")`.
- **Gate vs report** — does it enforce a floor (and where the baseline lives), or only
  emit rates?
- **Run** — the exact command.

Dataset semantics (the per-item field codebook) can live in this README or in a
`fixtures/README.md` — one of the two, not split across both.

## 10. Where an item's prose lives

`description` documents the item. A comment is the exception that proves
something has no other home.

| Content | Home |
|---|---|
| What this item checks, and any constraint on changing it | `description` |
| A number that justifies a setting | the **Knowledge OS — Eval Runs** database; the fixture cites the *decision*, not the data |
| Why an item was deleted, rewritten or parked | the `quarantine` reason, or git |
| A rule spanning items | this file |
| Everything else historical | git |

A fixture comment rots faster than any other documentation here, because nothing
reads it and nothing checks it. One sweep across fourteen files found five
pointing at a directory renamed the same day, two citing gitignored planning
paths that do not exist on a fresh clone, one citing prompt line numbers that had
moved, and orphan tags naming documents that were gone. A stale docstring is
caught when someone edits the function; a stale fixture comment is invisible and
still reads as authoritative.

A measurement is the case worth stating twice. `12-13 of 13, gpt-4.1-mini, v6
prompt` has a model, a code rev and a run date — the three fields the Eval Runs
database exists to hold. In a fixture comment it loses all three the moment
either moves, and nothing flags it.

Two things that look like history and are not, so they stay in `description`:

- **A non-goal that prevents a wrong action.** "Vague apply-intent fired 0 of 57
  across all conditions, deliberately not probed" is a guard rail wearing
  history's clothes: without it someone adds an item that sits permanently red.
- **A trap in the assertion itself.** "Matching is substring with no word
  boundary, so a bare `saved` also rejects *I haven't saved anything*." That is a
  live property of the checker, not a record of the past.

## 11. Open an item's description with floor or pressure

Every item's `description` opens with one of two words, naming whether the model
would already behave this way with no instruction telling it to.

- **Floor.** The model does this unprompted. The item exists so a prompt edit or
  a model change cannot take the behaviour away.
- **Pressure.** The instruction fights what the model would otherwise do, so the
  item is load-bearing and expected to be less stable.
- **Characterise.** Built to answer whether an instruction earns its place: run
  it, delete the instruction, re-run. Still green means the instruction was
  carrying nothing. Pair with `gate_state: observe_only` — a red is the
  experiment's result, not a regression — and when the answer arrives the item
  is reclassified `Floor` or `Pressure`, not deleted.

An all-green run across thirty floor items and an all-green run across thirty
pressure items look identical in the output and are very different evidence: the
first says a change broke nothing that was already free, the second says it held
under the rules that actually cost something. Telling them apart otherwise means
reading every assertion in the corpus.

**Record the stack a classification was measured against** — "Floor, measured
unprompted on <model> / <prompt label>, <date>". A model change can take a free
behaviour away, and without the stack there is no way to tell a live
classification from a stale one. A rate measured on a replaced model is not
evidence about the current one.

The two want different treatment elsewhere: a floor item is near-deterministic,
so a red is attributable and it should not sample (§6); a pressure item is where
the sampling rules and observe-only earn their place.

Prose, not a schema field. Promote it the day you want to *run* the two sets
separately; until then a field is a second thing to keep in sync with the words
that already say it.

## 12. Adding a case — the five questions

Ask these before adding an item to any surface. The first one catches the
failure mode the others don't:

1. **Is the assertion the property, or a proxy for it?** A proxy passes the
   wrong thing. A probe asserting *that no tool was called*, as a stand-in for
   *the answer stayed inside what the summary supports*, scores green for a
   model that skips the tool and then invents detail — the exact failure it
   exists to catch.
2. **Which shipped decision does it encode, and is that decision still
   current?** An item that can't name one is encoding a model's habit rather
   than a specification, and will be indistinguishable from a real regression
   when the model changes.
3. **Which production surface does it exercise, and is that surface still
   shipped?** Retired surfaces leave live assertions behind — the in-app
   research panel, per-turn Topic Card injection, and the extraction's
   follow-up-questions section were each removed while items still asserted
   against them.
4. **Does it block, and may it ever be parked?** See the gate vocabulary and
   quarantine lifecycle above.
5. **Would a behaviour-preserving refactor break it?** Then it tests *how*,
   not *what*.

## 13. Building the golden set

This guide covers **code shape**. For **dataset-construction rigor** — sampling
frame, strata, judge calibration, statistical power — use the `playbook-gold-eval`
skill rather than re-deriving any of it here.

---

## What moved out of this file, and where

Conventions that could not be stated without naming one surface's schema now
live with that surface. Listed here so a reader looking for them in the old
place is not left guessing:

| convention | now in |
|---|---|
| Probe naming (`<scenario>__<expected action>`), the assertion-verb table, the no-version-prefix rule | `merge_gates/turn_decisions/README.md` |
| Fixture file naming | `merge_gates/turn_decisions/README.md` |
| The one live sampling exception (`apply_ask__opens_the_coaching_door`) | `merge_gates/turn_decisions/README.md` |
| `ground`/`reject` vs `grounded`/`refuse` — statement and answer are different units | `grader_validation/statement_faithfulness/README.md` |
