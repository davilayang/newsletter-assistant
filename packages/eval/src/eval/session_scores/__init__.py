"""Post-session evaluators — code-based, deterministic scorers that run after a voice
session completes, scoring its transcript and tool-call timeline.

These are the evaluators wired into the runtime by `services/agent/src/agent/evaluators/run.py`;
their scores are posted to Langfuse traces and persisted in `sessions.db`.

Offline A/B of prompt candidates has no package in this repo; it is done by
hand in the workbench notebooks under `packages/eval/notebooks/`.
"""
