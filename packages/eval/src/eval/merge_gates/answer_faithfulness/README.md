# answer_faithfulness

Offline eval for the voice agent's `ask_about_content` tool — the tool that
answers deep-dive follow-up questions about a fetched article (defined in
`services/agent/src/agent/tools/content.py`; the grounding primitives it calls
live in `packages/core/src/core/grounding.py`). See
[`../../../../STYLEGUIDE.md`](../../../../STYLEGUIDE.md) for the cross-surface
conventions this follows.

## Role — regression-floor (standing gate)

One shipped subject, one job: catch a prompt / model / schema change to
`ask_about_content` that drops the answer `acceptable` rate below the committed
baseline. No arms, no candidate registry — the answer-shape decision race (a
narrative-first vs statements-first `ContentAnswer`) is over; production ships the
statements-first shape (`statements` declared before `rendered_answer`, so under strict
`json_schema` decoding the model commits cited statements first and the spoken
narrative is generated conditioned on them — grounding-by-construction). This
surface scores exactly that one shipped shape.

## Subject seam

Scores the shipped `ask_about_content` answer path via the SAME functions
production uses (no fork): numbers the source into citable units
(`core.grounding.build_citable_units`), composes the instruction with
`core.grounding.compose_answer_instruction` (shared with production `content.py` and
the `verifier` eval), and runs the answer sub-agent (`core.llm.call_structured`
against the production `ContentAnswer` schema). `runner.run_shipped` is the single
subject; if prod's prompt or schema changes, this eval follows automatically.

## Axes

- **Deterministic (pure, offline):** in `scorers.py` —
  - `cite_leak` (regex — a stray `[i]` citation marker leaking into spoken text).
  - `index_correctness` — **evidence recall**: do the cited unit indices cover the
    gold `load_bearing` facts. Citations are pooled across statements, so this axis
    alone cannot tell a well-grounded answer from indiscriminate citation; scoped
    to `load_bearing` facts so it counts the same set the jury packet lists.
  - `citation_precision` — per statement, the share of its cited units that share
    content vocabulary with the statement text. This is what makes shotgun citation
    lose: on the 31-item gold the real run scores 0.51, the same run with every
    statement citing every unit scores 0.11, and shifting every citation by five units
    scores 0.19. Lexical, so a faithful paraphrase over different wording also
    scores low — it is a relative floor against `baseline.json`, not an absolute
    grounding rate.
- **Judge-scored (semantic):** `must_recall` (per-fact coverage), `on_question`,
  `over_refuse`, `flags_boundary`, narrative `leak` — scored by a **cross-family
  subagent jury run by hand** (not in code: `langchain_anthropic` isn't wired and
  a same-family judge self-prefers), against `jury.build_labeling_packet`, then
  merged via `runner.merge_verdicts`. `jury.py` also holds the held-out
  calibration split that checks the jury against `grader_validation/hand_verdicts.jsonl` before
  it's trusted.

These combine into the `acceptable()` composite (`schema.py`), leak-averse at
4:1 (a fabrication costs 4× a missed required fact).

**Note on `grader_validation/hand_verdicts.jsonl`:** it is the jury-reliability calibration
corpus — human verdicts used to validate the cross-family jury, not part of the
live subject. It is keyed by `iid` (one verdict per gold item); the earlier
two-arm labels from the decision race were reduced to the shipped subject's set
when the race collapsed.

## Gate vs report

Regression **gate**, not report-only (this IS the merge gate for
prompt/model/schema changes to `ask_about_content`, per the project's
prompt-change merge gate). House-style: a committed `baseline.json` the shim
asserts against.

- The **deterministic axes** (`cite_leak_rate`, `mean_index_correct_rate`,
  `mean_citation_precision`) are gated **automatically** by the pytest shim via
  `runner.check_regression` (flags any axis more than `tol=0.05` worse than
  baseline; `mean_citation_precision` gets 0.15 instead — it measured a 0.06
  standard error of the mean across the 31 items, so 0.05 would fire on
  run-to-run noise, while 0.15 still sits far inside the 0.40 gap to a
  shotgun-citing run).
- The full **`acceptable`** floor needs the hand-run jury merged in, so it stays
  a **documented manual pass** at prompt-change time, not a headless assertion.
  In style-guide vocabulary that makes `acceptable` **observe-only** as far as
  CI is concerned — nothing automated blocks on it. Calling it a soft-gate
  would overstate what runs unattended.

`baseline.json` is recorded from the first real run against the shipped shape
(`{"cite_leak_rate", "mean_index_correct_rate", "mean_citation_precision", "n",
"recorded"}`); until it
exists the shim skips with a record instruction.

## Run

```bash
# deterministic regression gate (raises without .env.eval — see EVAL_GATE_REQUIRED)
uv run poe test-answer-faithfulness

# dump per-item outputs + jury labeling packets (runs/, gitignored)
uv run python -m eval.merge_gates.answer_faithfulness.runner

# re-record the committed floor from a fresh run (writes baseline.json)
uv run python -m eval.merge_gates.answer_faithfulness.runner --record-baseline
```

A re-record produces headline numbers, so it also earns rows in the Notion
"Knowledge OS — Eval Runs" database (one per `(Benchmark, Metric, Value)` with
`N`, `Model`, `Code rev`, `Run date`, and self-contained `Notes`) — see the
recording rule at the top of [`../../../../README.md`](../../../../README.md).
`baseline.json` is what the gate reads; the Notion rows are the cross-session
history of how the number moved and why. Surface the rows and confirm before
writing.

The jury pass is hand-run: the `python -m` dump writes `runs/packets.jsonl`;
score those with a cross-family subagent jury, then merge via
`runner.merge_verdicts` for the full `acceptable` view.

## Dataset semantics

The per-item field codebook (`gold.jsonl` / `cases.jsonl` / `grader_validation/hand_verdicts.jsonl`
schema, `must_cover` floor-not-ceiling, tie-break rules, strata tags) lives in
[`fixtures/README.md`](fixtures/README.md).
