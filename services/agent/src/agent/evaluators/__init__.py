# services/agent/src/agent/evaluators/__init__.py
"""Code-based evaluators for production session quality.

These run at session end (inline, fast, deterministic) to score sessions.
Scores can be posted to Langfuse traces or queried locally from sessions.db.

Evaluators by data source:
  - write_gate:       tool_calls + turns — write-tools preceded by user request
  - markdown:         turns — no markdown syntax in assistant speech
  - response_length:  turns — appropriate length for voice (summary vs chat)
  - latency:          llm_events — TTFT and fallback rate
  - tools:            tool_calls — error rate, duplicate calls
"""

from agent.evaluators.markdown import MarkdownResult, check_markdown_leakage
from agent.evaluators.response_length import check_response_length
from agent.evaluators.write_gate import check_write_gate_compliance

__all__ = [
    "check_write_gate_compliance",
    "check_markdown_leakage",
    "check_response_length",
    "MarkdownResult",
]
