"""Offline benchmark suites — orchestrators that score candidates against a golden fixture.

Distinct from `eval.post_session.*` (the per-session evaluators that run after
a production session ends). A benchmark suite has its own fixture format,
runner, and scorers, and produces a comparison report (e.g. A/B win-rate,
per-item verdicts).

Suites today:
- `extraction` — extraction-prompt A/B harness (spec §5).

Future siblings (no churn to existing suites when added):
- `main_agent` — voice-agent system-prompt A/B
- `session_summary` — summary-prompt A/B
- `retrieval` — vector / semantic search benchmark

Shared infrastructure (cross-suite LLM judges, etc.) is currently colocated
inside the suite that needs it (e.g. `benchmark/extraction/judges/`). When a
second suite needs the same infra, lift it to `benchmark/judges/` etc.
"""
