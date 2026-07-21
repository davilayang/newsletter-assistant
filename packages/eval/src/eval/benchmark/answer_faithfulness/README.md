# answer_faithfulness

Offline eval for the voice agent's `ask_about_content` tool — the tool that
answers deep-dive follow-up questions about a fetched article (defined in
`services/agent/src/agent/tools/grounding.py`). See
[`../../../STYLEGUIDE.md`](../../../STYLEGUIDE.md) for the cross-surface
conventions this follows.

## Role — standing regression floor (residual decision-race arms, collapse pending)

Standing job: a **regression floor** — catch a prompt / model / schema change to
`ask_about_content` that drops the `acceptable` rate below the shipped baseline.

It still carries a finished decision race's machinery — the arms `C` (shipped,
narrative-first) and `claims_first` (the decided winner, not yet shipped) in
`arms.py`, plus the McNemar path in `runner.py`. Per the style guide's lifecycle
rule, once the production flip ships, collapse to the single shipped subject
(drop the arm registry, the `arm` field, McNemar) and converge the run seam onto
`grounding.compose_answer_instruction` (today `arms.py` rebuilds the instruction
locally). Until then the two arms coexist by design.

## Subject seam

Scores the `ask_about_content` answer path: numbers the source into citable
units (`grounding.build_citable_units`), runs the answer sub-agent
(`core.llm.call_structured` against the `ContentAnswer` schema), and scores the
result. Target seam for the instruction is `grounding.compose_answer_instruction`
(shared with production `content.py` and the `verifier` eval); see the role note
above for the current gap.

## Axes

- **Deterministic (pure, offline):** `cite_leak` (regex — a stray `[i]` citation
  marker leaking into spoken text) and `index_correctness` (do the cited unit
  indices cover the gold `must_cover` facts) — in `scorers.py`.
- **Judge-scored (semantic):** `must_recall` (per-fact coverage), `on_question`,
  `over_refuse`, `flags_boundary`, narrative `leak` — scored by a **cross-family
  subagent jury run by hand** (not in code: `langchain_anthropic` isn't wired and
  a same-family judge self-prefers), against `jury.build_labeling_packet`, then
  merged via `runner.merge_verdicts`. `jury.py` also holds the held-out
  calibration split that checks the jury against `hand_verdicts.jsonl` before
  it's trusted.

These combine into the `acceptable()` composite (`schema.py`), leak-averse at
4:1 (a fabrication costs 4× a missed required fact).

## Gate vs report

Regression **gate**, not report-only. The deterministic axes run headless; the
full `acceptable` gate needs the hand-run jury pass merged in. No committed
baseline artifact yet — the shipped arm's measured rates are the current
reference; a `baseline.json` the shim asserts against is the intended end state
(part of the pending collapse).

## Run

```bash
# deterministic half (needs OPENAI key to run the arms; scoring is offline)
uv run python -m eval.benchmark.answer_faithfulness.runner --arms C,claims_first
```

The jury pass is hand-run: dump labeling packets, score with a cross-family
subagent jury, then merge. Post-collapse this becomes a `poe test-answer-faithfulness`
pytest shim (see the style guide's Run-mode rule).

## Dataset semantics

The per-item field codebook (`gold.jsonl` / `cases.jsonl` / `hand_verdicts.jsonl`
schema, `must_cover` floor-not-ceiling, tie-break rules, strata tags) lives in
[`fixtures/README.md`](fixtures/README.md).
