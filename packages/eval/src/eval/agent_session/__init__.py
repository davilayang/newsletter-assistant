"""`eval.agent_session` — full-agent session harness.

Boots `NewsletterAssistant` with production composers, mocks at the
fetcher boundary, runs real tool bodies, asserts on DB rows + tool args +
latency + turn shape + session lifecycle.

Sibling to `eval.llm_probe` (LLM-direct, no agent boot).
"""
