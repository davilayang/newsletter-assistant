# newsletter-eval — style guide

Normative conventions for every eval surface under `src/eval/<category>/`, so a
later session can build or clean up a surface consistently instead of
re-deriving the pattern. One rule per axis. The rules encode the smallest thing
that prevents the next divergence — not a research-grade handbook. **Diverge
only with a stated reason in the category's own README**, never by quietly
breaking a rule.

## Declare the surface's role

Every surface is exactly one of a closed set of five roles (a surface may hold
more than one role's files, but then each file's role must be labelled). Each
role has exactly one owning top-level category under `src/eval/`:

- **decision-race** (owned by `ab_tests/`) — choosing between candidate
  configs. A named-candidate registry, `run_arm`-style dispatch, and paired
  significance tests (McNemar) are legitimate *here*.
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

## Gate vocabulary

Every axis a surface scores is exactly one of three gate states:

- **hard-gate** — deterministic check, merge-blocking. No judge involved
  (e.g. a citation-marker leak check, an index-correctness check).
- **soft-gate** — judge- or otherwise-stochastic-scored, blocks only on a
  clear regression; results in the gray band route to human review instead
  of an automatic block.
- **observe-only** — reported, never blocks. The default state for a new
  judge axis.

A judge axis may **not** be promoted from observe-only to a gate (hard or
soft) until it's been calibrated against a human-labelled set — kappa
agreement between judge and human should approach human-human agreement.
That calibration work is exactly what `grader_validation/` exists for; an
un-calibrated judge staying observe-only is the expected, correct state, not
a gap to rush.

## Grader / harness / human

Three distinct actors get confused if not pinned down:

- **grader (aka judge)** — the automated verdict-maker inside an eval (an LLM
  call, a rubric-scorer, a lexical check). Trusted to score at scale only
  after validation in `grader_validation/`. Often powered by the model
  configured as `EVAL_MODEL` — but this is **not** the same thing as an
  interactive design-advisor session (e.g. `codex-advisor`, a Claude second
  opinion); those are one-off human-facing critiques, not a scoring
  component wired into a pipeline.
- **harness** — the loader / dispatcher / runner plumbing that gets a golden
  item to the grader and a verdict back out. Validated by ordinary unit
  tests ("does it run, does it wire the right arguments") — not by
  `grader_validation/`, which is about verdict quality, not plumbing
  correctness.
- **human** — the hand-labeller producing ground truth. The reference every
  grader is checked against before it's trusted unsupervised.

## The contract — one rule per axis

| Axis | Rule |
|---|---|
| **Fixtures** | If a category has fixtures, they live in `src/eval/<category>/fixtures/`. One fixture home per category — no `tests/eval/fixtures/`, no top-level `scenarios/`. |
| **Docs** | Every load-bearing category has `src/eval/<category>/README.md` (minimum contract below). The top-level `README.md` is the index — link out, don't duplicate. This style guide is the one shared doc; conventions live here, not copied per category. |
| **Tests** | Harness-shim entry points live in `tests/agent/` (one shim per category, e.g. `test_llm_probes.py`). Module unit tests live in `tests/eval/`. |
| **Naming** | Soft default module names — `schema.py` (golden-item + score + report), `runner.py`, `scorers.py`, `loader.py`. Match them unless there's a reason not to. No mandated runner call-shape. |
| **Subject seam** | Score the *real* production seam — import the shipped composer/function (`agent.tools.grounding.compose_answer_instruction`, `core.prompts.composers`). Local per-item assembly (slotting the question into a shared instruction) is fine; **forking the prompt body into the eval is not**. The test: if prod's prompt changes, does the eval follow automatically? If not, you've made a silent copy that will drift. This extends to helpers: an eval helper used by more than one category belongs in `_shared/`, not copy-pasted per category. If the helper encodes a prod invariant the eval must not fork (e.g. how a grounding citation is formatted), the single writer for that logic lives in `core` (e.g. `core.grounding_format`) and the eval imports it — it never re-derives the format itself. |
| **Determinism** | Deterministic scorers are **pure — no network**. Isolate every API call in one clearly-named function (e.g. `run_one`, `run_and_score_deterministic`) and keep scoring / merge / aggregate / report pure so they unit-test offline. This is the anti-spaghetti rule. |
| **Judge / jury** | Use an LLM judge **only for genuinely semantic axes** (faithfulness, coverage, on-question). Mechanical axes stay deterministic. A judge from the system-under-test's own model family self-prefers — prefer cross-family; a hand-run subagent jury is a valid substitute when in-code judging isn't wired. Say which in the category README. |
| **Run mode** | Default: a *regression floor meant to gate merges* → pytest shim + `poe` task (env-skips without `.env.eval`). An *iteration / forensic workbench* → `python -m …` CLI or notebook, dumping to `results/`. A CLI-plus-manual-pass surface is acceptable for a small tool — don't force a shim purely for symmetry — but a floor that actually blocks a merge wants the shim. |
| **Baseline / gate** | **When** a surface enforces a numeric floor, the floor is a committed artifact (fixture / JSON) the shim asserts against — not re-derived at runtime. Report-only surfaces (observe-only tools) emit their rates and gate nothing live; say so in the README. |

Surface-specific implementation rules (e.g. `agent_session`'s fetcher-boundary
mock) live in that category's README, not here — this guide stays
cross-surface.

## Verdict vocabulary — claim vs answer are different units

`ground` (claim verdict, ≈ "grounded") and `reject` (claim verdict, ≈
`refuse`'s answer-level counterpart) sound like synonyms across the two
verifiers but are **deliberately left uncoupled** — don't merge them into one
verdict enum.
They score different units of analysis: `ground`/`reject` on the claim side
is a per-claim verdict and carries a leap-type classification plus
`hedge_quality`, neither of which the per-answer verifier (which produces
`grounded`/`refuse` on the whole answer) has an analog for. Collapsing the
two loses that extra structure on the claim side.

## Every category needs a README

`src/eval/<category>/README.md` states, minimally:

- **Role** — decision-race / regression-floor / grader-validation / monitor / forensics (above), and any pending collapse.
- **Purpose + subject** — what it evaluates and which production seam it scores.
- **Axes** — what's measured; which are deterministic vs judge-scored.
- **Gate vs report** — does it enforce a floor (and where the baseline lives), or only emit rates?
- **Run** — the exact command.

Dataset semantics (the per-item field codebook) can live in this README or in a
`fixtures/README.md` — one of the two, not split across both.

## Building the golden set

This guide covers **code shape**. For **dataset-construction rigor** — sampling
frame, strata, judge calibration, statistical power — use the `playbook-gold-eval`
skill rather than re-deriving any of it here.
