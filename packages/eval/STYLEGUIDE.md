# newsletter-eval — style guide

Normative conventions for every eval surface under `src/eval/<category>/`, so a
later session can build or clean up a surface consistently instead of
re-deriving the pattern. One rule per axis. The rules encode the smallest thing
that prevents the next divergence — not a research-grade handbook. **Diverge
only with a stated reason in the category's own README**, never by quietly
breaking a rule.

## Declare the surface's role

Every surface is exactly one of three roles (a surface may hold more than one
role's files, but then each file's role must be labelled):

- **decision race** — choosing between candidate configs. A named-candidate
  registry, `run_arm`-style dispatch, and paired significance tests (McNemar)
  are legitimate *here*.
- **standing regression floor** — one shipped subject scored against a
  committed baseline. No arms, no candidate registry — one flow.
- **calibration tooling** — checks a judge/jury against hand labels before it's
  trusted to score at scale.

**When a decision race graduates** (a winner is chosen and shipped), you must
either **collapse** the surface to the single shipped subject, or **explicitly
label** the leftover candidate machinery and rejected-candidate artifacts as
historical / calibration-only. Do not leave a finished race's multi-arm shape
sitting unlabelled inside a regression floor — the next session can't tell which
candidate set is canonical, or whether the significance-test path still decides
anything or is just residue. State the current role, and any pending collapse,
at the top of the category README.

## The contract — one rule per axis

| Axis | Rule |
|---|---|
| **Fixtures** | If a category has fixtures, they live in `src/eval/<category>/fixtures/`. One fixture home per category — no `tests/eval/fixtures/`, no top-level `scenarios/`. |
| **Docs** | Every load-bearing category has `src/eval/<category>/README.md` (minimum contract below). The top-level `README.md` is the index — link out, don't duplicate. This style guide is the one shared doc; conventions live here, not copied per category. |
| **Tests** | Harness-shim entry points live in `tests/agent/` (one shim per category, e.g. `test_llm_probes.py`). Module unit tests live in `tests/eval/`. |
| **Naming** | Soft default module names — `schema.py` (golden-item + score + report), `runner.py`, `scorers.py`, `loader.py`. Match them unless there's a reason not to. No mandated runner call-shape. |
| **Subject seam** | Score the *real* production seam — import the shipped composer/function (`agent.tools.grounding.compose_answer_instruction`, `core.prompts.composers`). Local per-item assembly (slotting the question into a shared instruction) is fine; **forking the prompt body into the eval is not**. The test: if prod's prompt changes, does the eval follow automatically? If not, you've made a silent copy that will drift. |
| **Determinism** | Deterministic scorers are **pure — no network**. Isolate every API call in one clearly-named function (e.g. `run_one`, `run_and_score_deterministic`) and keep scoring / merge / aggregate / report pure so they unit-test offline. This is the anti-spaghetti rule. |
| **Judge / jury** | Use an LLM judge **only for genuinely semantic axes** (faithfulness, coverage, on-question). Mechanical axes stay deterministic. A judge from the system-under-test's own model family self-prefers — prefer cross-family; a hand-run subagent jury is a valid substitute when in-code judging isn't wired. Say which in the category README. |
| **Run mode** | Default: a *regression floor meant to gate merges* → pytest shim + `poe` task (env-skips without `.env.eval`). An *iteration / forensic workbench* → `python -m …` CLI or notebook, dumping to `results/`. A CLI-plus-manual-pass surface is acceptable for a small tool — don't force a shim purely for symmetry — but a floor that actually blocks a merge wants the shim. |
| **Baseline / gate** | **When** a surface enforces a numeric floor, the floor is a committed artifact (fixture / JSON) the shim asserts against — not re-derived at runtime. Report-only surfaces (observe-only tools) emit their rates and gate nothing live; say so in the README. |

Surface-specific implementation rules (e.g. `agent_session`'s fetcher-boundary
mock) live in that category's README, not here — this guide stays
cross-surface.

## Every category needs a README

`src/eval/<category>/README.md` states, minimally:

- **Role** — decision race / regression floor / calibration tooling (above), and any pending collapse.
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
