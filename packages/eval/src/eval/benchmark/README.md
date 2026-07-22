# `eval.benchmark` — offline prompt-iteration A/B

Real-LLM × fixture-corpus × judge-graded regression/report harnesses that
score a candidate against a held-out gold set.

Note: the extraction-prompt A/B suite that used to live at
`benchmark/extraction/` has moved to
`packages/eval/src/eval/ab_tests/extraction/` (see its own README) — it is
a decision-race harness (pick a winner among prompt variants before
shipping), which is a different job from the regression/report suites
below.

Three suites remain here:
- `verifier/` — offline **baseline harness** for the `ask_about_content`
  in-tool grounding verifier's lexical check (pytest-driven, `poe
  test-verifier`; not an A/B). `ask_about_content` is observe-only, so
  nothing live gates on this anymore — it reports precision/recall (both
  directions report-only) so a future semantic verifier can be raced against
  the lexical baseline. See `verifier/README.md`.
- `answer_faithfulness/` — the **standing regression floor for the shipped
  `ask_about_content` answer shape**, on a 31-item gold set. One subject: the
  production `ContentAnswer` schema (claims declared before `rendered_answer`, so
  under strict `json_schema` decoding the model commits cited claims before
  writing the spoken narrative — grounding-by-construction). Scored through the
  same seam prod uses (`grounding.compose_answer_instruction` +
  `build_citable_units`), no prompt fork. Two deterministic axes run
  offline-from-codebase (needs only the OpenAI key to run the sub-agent, no
  external judge): a regex `cite_leak` check for spoken `[i]` citation markers,
  and `index_correctness` — whether cited unit indices cover the gold
  `must_cover` facts. A third axis (`must_recall` / `on_question` / `over_refuse`
  / `flags_boundary` / narrative `leak`) is scored by a cross-family subagent
  jury run by hand (not in code) against `jury.build_labeling_packet`, then
  merged in via `runner.merge_verdicts`. **`must_recall` is scored per-fact**:
  the packet numbers the load-bearing `must_cover` facts and the jury marks each
  present/absent (`facts_present`); `jury.must_recall_from_facts` computes the
  fraction — this replaced an earlier holistic float that two cross-family jurors
  scored inconsistently (calibration 0.60 → 0.90). `run_and_score_deterministic`
  is the only function that calls the OpenAI API; `merge_verdicts`, `report`, and
  `check_regression` are pure and unit-tested
  (`tests/eval/test_answer_faithfulness_gold.py`). **Gate:** `uv run poe
  test-answer-faithfulness` asserts the deterministic axes against a committed
  `baseline.json` (via `check_regression`, env-skips without `.env.eval`); the
  full `acceptable` floor needs the hand-run jury and stays a documented manual
  pass. `uv run python -m eval.benchmark.answer_faithfulness.runner` records the
  baseline + dumps `runs/outputs.jsonl` + `runs/packets.jsonl` (gitignored run
  artifacts) for the jury pass. `hand_verdicts.jsonl` is the jury-reliability
  calibration corpus (validates the jury against human labels), not the live
  subject.
- `claim_faithfulness/` — the **claim-level companion gold** to
  `answer_faithfulness/`. Where the answer gold's `must_cover` floor catches
  content the answer *missed*, this gold catches content the answer
  *fabricated / overstated*, labelling each individually emitted claim ternary
  `ground` / `hedge` / `reject` against the numbered source. 100 hand-labelled
  claims — harvested from real arm runs (neg-polarity / synthesis / extractive
  strata) plus an Opus-constructed controlled half that guarantees 6-type leap
  coverage — labelled by a blind cross-family (Fable) subagent jury with human
  adjudication on every `reject` + negative-polarity claim. **Report-only
  calibration tooling**: it validates the blind judge against construction
  intent (κ=0.73) and gates nothing live; the committed `fixtures/screen_gold.jsonl`
  is what a future derived-claim verify-method decision race will assert
  against. Deterministic strata tagging (`harvest.stratum_tags`) and the κ
  computation are pure/offline; the labeling flow is hand-run (no in-code judge —
  a same-family judge self-prefers). Unit tests:
  `tests/eval/test_claim_faithfulness_gold.py`. See `claim_faithfulness/README.md`.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a real session after it ends | `post_session` |
| Catch a pre-merge regression on tool selection or response text | `llm_probe` |
| Catch a pre-merge regression on DB writes / latency / turn shape | `agent_session` |
| **Compare prompt A vs prompt B on a held-out corpus** | `benchmark` |
| Re-run one production turn through prompt / policy variants | `replay` |

## Layout

```
benchmark/
├── README.md
├── verifier/                               grounding-verifier offline baseline harness — see verifier/README.md
├── answer_faithfulness/                    single-subject regression floor for the shipped answer shape (deterministic axes gated vs baseline.json, narrative axis merged from a hand/subagent jury)
│   ├── fixtures/                           gold.jsonl, cases.jsonl, hand_verdicts.jsonl (jury calibration set), README.md (codebook)
│   ├── baseline.json                       committed deterministic floor the shim asserts against (recorded from first shipped-shape run)
│   ├── schema.py                           GoldItem, Case, ItemOutput, NarrativeVerdict, acceptable()
│   ├── scorers.py                          cite_leak, hygiene (dangling/uncited/coverage), index_correctness
│   ├── jury.py                             build_labeling_packet, must_recall_from_facts, calibration_split, calibration_agreement (hand-run jury tooling)
│   └── runner.py                           run_shipped (single subject, via compose_answer_instruction) + run_and_score_deterministic (API), merge_verdicts / report / check_regression (pure)
├── claim_faithfulness/                     claim-level companion gold (fabrication/overstatement) — report-only calibration tooling, see claim_faithfulness/README.md
│   ├── fixtures/                           pilot_* + screen_* claims/gold/intended jsonl (100-claim ternary gold + codebook README)
│   ├── schema.py                           HarvestedClaim, ClaimVerdict
│   ├── harvest.py                          explode arm-run claims → per-claim rows + stratum_tags (pure)
│   └── label_io.py                         blind labeling-packet builder, ternary loaders, Cohen's κ agreement
```

(`extraction/` used to live here too — moved to
`packages/eval/src/eval/ab_tests/extraction/`; see its own README for
that suite's pipeline, running instructions, and public surface.)

## Adding a new benchmark suite

Create a sibling package with its own `schema.py`, `fixtures/`,
`scorers.py`, and `runner.py` — same shape as `verifier/`,
`answer_faithfulness/`, or `claim_faithfulness/`. A new
*decision-race* suite (pick a winner among prompt/model variants
before shipping, rather than gate a regression floor) belongs under
`eval.ab_tests` instead — see `ab_tests/extraction/README.md` for that
pattern.
