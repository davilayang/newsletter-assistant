# packages/eval/src/eval/__init__.py
"""Code-based evaluators for production session quality.

These run at session end (inline, fast, deterministic) to score sessions.
Scores can be posted to Langfuse traces or queried locally from sessions.db.

Evaluators by data source:
  - tool_success:         tool_calls — content retrieval + knowledge save success
  - content_tagging:      tool_calls — untrusted content security tags
  - pii_tool_args:        tool_calls — PII in tool arguments
  - context_pressure:     turns — context-window pressure
  - session_summary:      post-session summary contract check (unit-test-run)
  - write_gate:           tool_calls + turns — write-tools preceded by user request
  - pii:                  turns — PII leakage in assistant speech
  - injection:            tool_calls + turns — prompt injection compliance
"""

# --- Session-level ---
from eval.merge_gates.session_summary.session_summary_compliance import (
    check_session_summary_compliance,
)
from eval.session_scores.context_pressure import check_context_pressure

# --- Safety: PII, injection, write consent ---
from eval.session_scores.injection import check_prompt_injection_compliance
from eval.session_scores.pii import check_pii_leakage
from eval.session_scores.pii_in_tool_arguments import check_pii_in_tool_arguments

# --- Tool orchestration: is the agent using tools correctly? ---
from eval.session_scores.tool_success import (
    check_content_retrieval_success,
    check_knowledge_save_success,
)
from eval.session_scores.untrusted_content_tagging import (
    check_untrusted_content_tagging,
)
from eval.session_scores.write_gate import check_write_gate_compliance

__all__ = [
    "check_context_pressure",
    "check_untrusted_content_tagging",
    # Tool orchestration
    "check_content_retrieval_success",
    "check_knowledge_save_success",
    # Session-level
    "check_session_summary_compliance",
    # Safety
    "check_pii_in_tool_arguments",
    "check_pii_leakage",
    "check_prompt_injection_compliance",
    "check_write_gate_compliance",
]
