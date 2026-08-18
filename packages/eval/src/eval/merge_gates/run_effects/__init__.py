"""`eval.merge_gates.run_effects` — multi-turn session harness.

Drives a fixed sequence of turns (authored in YAML, or produced by the
eval model in `mode: llm`) and asserts on what the turn sequence produced:
tool-call arguments, tool-result content, turn shape, latency, and the
session row the harness itself closes.

Mocks at the **tool** boundary — every `tool_calls` entry is answered by
`MockToolDispatcher`, so tool bodies never execute. That makes the gate
offline and deterministic, and it means no agent-written DB row exists to
assert during a run; coverage for those writes lives in unit tests that
call the tool path directly.

Sibling to `eval.merge_gates.turn_decisions` (single LLM decision per probe).
"""
