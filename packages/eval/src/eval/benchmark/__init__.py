"""Offline benchmark suites — orchestrators that score candidates against a golden fixture.

Distinct from `eval.post_session.*` (the per-session evaluators that run after
a production session ends). A benchmark suite has its own fixture format,
runner, and scorers, and produces a comparison report (e.g. A/B win-rate,
per-item verdicts).

No suites live directly under this package any more — `answer_faithfulness`
(the standing regression floor for the shipped `ask_about_content` answer
shape) moved to `eval.merge_gates.answer_faithfulness`: it runs in CI and
blocks the PR on a shipped-shape regression, which is a `merge_gates` job,
not a `benchmark` one.

The extraction-prompt decision race (candidate-A-vs-B before shipping) lives
under `eval.ab_tests.extraction`, not here — it picks a winner rather than
gating a regression floor. `verifier` and `claim_faithfulness` — the harnesses
measuring whether an automated grader matches human ground truth — moved to
`eval.grader_validation`, not here.

Shared infrastructure (cross-suite LLM judges, etc.) is currently colocated
inside the suite that needs it. When a second suite needs the same infra,
lift it to `benchmark/judges/` etc.
"""
