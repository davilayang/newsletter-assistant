# services/agent/src/agent/evaluators/__init__.py
"""Code-based evaluators for production session quality.

These run at session end (inline, fast, deterministic) to score sessions.
Scores can be posted to Langfuse traces or queried locally from sessions.db.

Evaluators by data source:
  - write_gate:       tool_calls + turns — write-tools preceded by user request
  - markdown:         turns — no markdown syntax in assistant speech
  - response_length:  turns — appropriate length for voice (summary vs chat)
  - latency:          llm_events — TTFT latency
  - tools:            tool_calls — duplicate calls
  - content:          tool_calls + turns — title verbatim in speech
  - injection:        tool_calls + turns — prompt injection compliance
  - pii:              turns — PII leakage in assistant speech
  - rate_limit:       tool_calls — write-tool rate limiting
"""

from agent.evaluators.content import check_title_verbatim
from agent.evaluators.injection import check_prompt_injection_compliance
from agent.evaluators.latency import check_ttft_latency
from agent.evaluators.markdown import MarkdownResult, check_markdown_leakage
from agent.evaluators.pii import check_pii_leakage
from agent.evaluators.rate_limit import check_write_tool_rate
from agent.evaluators.response_length import check_response_length
from agent.evaluators.tools import check_duplicate_tool_calls
from agent.evaluators.write_gate import check_write_gate_compliance

__all__ = [
    "check_write_gate_compliance",
    "check_markdown_leakage",
    "check_response_length",
    "check_ttft_latency",
    "check_duplicate_tool_calls",
    "check_title_verbatim",
    "check_prompt_injection_compliance",
    "check_pii_leakage",
    "check_write_tool_rate",
    "MarkdownResult",
]
