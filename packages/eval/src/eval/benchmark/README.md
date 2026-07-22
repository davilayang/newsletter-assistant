# `eval.benchmark` — offline prompt-iteration A/B

Real-LLM × fixture-corpus × judge-graded regression/report harnesses that
score a candidate against a held-out gold set.

Note: the extraction-prompt A/B suite that used to live at
`benchmark/extraction/` has moved to
`packages/eval/src/eval/ab_tests/extraction/` (see its own README) — it is
a decision-race harness (pick a winner among prompt variants before
shipping), which is a different job from the regression/report suites
below.

Note: `verifier/` and `claim_faithfulness/` — the offline lexical-baseline
harness and the claim-level fabrication/overstatement gold — have moved to
`packages/eval/src/eval/grader_validation/` (see its own README). Both
measure whether an automated grader matches human ground truth, which is a
different job from `answer_faithfulness/`'s single-subject regression floor
below.

No suite remains here — `answer_faithfulness/` (the **standing regression
floor for the shipped `ask_about_content` answer shape**, on a 31-item gold
set) moved to `packages/eval/src/eval/merge_gates/answer_faithfulness/` (see
its own README): it runs in CI and blocks the PR on a shipped-shape
regression, which is a `merge_gates` job, not a `benchmark` one.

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
└── README.md
```

(`extraction/` used to live here too — moved to
`packages/eval/src/eval/ab_tests/extraction/`; see its own README for
that suite's pipeline, running instructions, and public surface.
`verifier/` and `claim_faithfulness/` used to live here too — moved to
`packages/eval/src/eval/grader_validation/`; see its own README.
`answer_faithfulness/` used to live here too — moved to
`packages/eval/src/eval/merge_gates/answer_faithfulness/`; see its own
README.)

## Adding a new benchmark suite

Create a sibling package with its own `schema.py`, `fixtures/`,
`scorers.py`, and `runner.py`. A new *decision-race* suite (pick a winner
among prompt/model variants before shipping, rather than gate a regression
floor) belongs under `eval.ab_tests` instead — see
`ab_tests/extraction/README.md` for that pattern. A suite that measures
whether an automated grader matches human ground truth (rather than gating
a regression floor) belongs under `eval.grader_validation` instead. A suite
that runs in CI and blocks the PR on a deterministic contract violation or a
shipped-shape regression (like `answer_faithfulness` above) belongs under
`eval.merge_gates` instead.
