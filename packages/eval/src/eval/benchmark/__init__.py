"""Offline benchmark suites — orchestrators that score candidates against a golden fixture.

Distinct from `eval.post_session.*` (the per-session evaluators that run after
a production session ends). A benchmark suite has its own fixture format,
runner, and scorers, and produces a comparison report (e.g. A/B win-rate,
per-item verdicts).

Suites today:
- `verifier`, `answer_faithfulness`, `claim_faithfulness` — regression floors
  and report-only calibration tooling for the shipped `ask_about_content`
  answer shape.

Future siblings (no churn to existing suites when added):
- `main_agent` — voice-agent system-prompt regression floor
- `session_summary` — summary-prompt regression floor

The extraction-prompt decision race (candidate-A-vs-B before shipping) lives
under `eval.ab_tests.extraction`, not here — it picks a winner rather than
gating a regression floor.

Shared infrastructure (cross-suite LLM judges, etc.) is currently colocated
inside the suite that needs it. When a second suite needs the same infra,
lift it to `benchmark/judges/` etc.
"""
