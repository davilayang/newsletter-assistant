"""Post-session evaluators — code-based, deterministic scorers that run after a voice
session completes, scoring its transcript and tool-call timeline.

These are the evaluators wired into the runtime by `services/agent/src/agent/evaluators/run.py`;
their scores are posted to Langfuse traces and persisted in `sessions.db`.

For prompt-tuning / offline A/Bs (e.g. extraction-prompt candidates), see
`eval.ab_tests`.
"""
