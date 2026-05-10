"""Offline benchmark suites — orchestrators that score candidates against a golden fixture.

Distinct from `eval.session.*` (the per-session evaluators run on production
session data). A bench suite has its own fixture format, runner, and scorers,
and produces a comparison report (e.g. A/B win-rate, per-item verdicts).

Suites today:
- `extraction` — extraction-prompt A/B harness (spec §5).

Future siblings (no churn to existing benches when added):
- `main_agent` — voice-agent system-prompt A/B
- `session_summary` — summary-prompt A/B
- `retrieval` — vector / semantic search benchmark

Shared infrastructure (cross-bench LLM judges, etc.) is currently colocated
inside the suite that needs it (e.g. `bench/extraction/judges/`). When a
second suite needs the same infra, lift it to `bench/judges/` etc.
"""
