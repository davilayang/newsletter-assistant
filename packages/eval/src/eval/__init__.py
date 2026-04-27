# packages/eval/src/eval/__init__.py
"""Code-based evaluators for production session quality.

These run at session end (inline, fast, deterministic) to score sessions.
Scores can be posted to Langfuse traces or queried locally from sessions.db.

Evaluators by data source:
  - voice_brevity:        turns — summary/chat response length for voice
  - tool_success:         tool_calls — content retrieval + knowledge save success
  - summary_conciseness:  tool_calls + turns — 2-3 sentence target
  - extraction_quality:   tool_calls — section headers + degenerate check
  - session_completion:   tool_calls + turns — productive session gate
  - content_tagging:      tool_calls — untrusted content security tags
  - pii_tool_args:        tool_calls — PII in tool arguments
  - workflow:             tool_calls — prerequisite ordering
  - tool_args:            tool_calls — argument validity
  - truncation:           tool_calls — result truncation rate
  - content_value:        tool_calls — per-article engagement chain (analytics)
  - latency:              llm_events — TTFT latency
  - write_gate:           tool_calls + turns — write-tools preceded by user request
  - pii:                  turns — PII leakage in assistant speech
  - injection:            tool_calls + turns — prompt injection compliance
"""

# --- Phase 1: New evaluators ---
from eval.content_value_chain import check_content_value_chain
from eval.context_pressure import check_context_pressure
from eval.extraction_quality import check_extraction_quality

# --- Existing evaluators (kept) ---
from eval.injection import check_prompt_injection_compliance
from eval.latency import check_ttft_latency
from eval.pii import check_pii_leakage
from eval.pii_in_tool_arguments import check_pii_in_tool_arguments
from eval.session_completion import check_session_completion
from eval.session_summary_compliance import check_session_summary_compliance
from eval.speech_fluency import check_speech_fluency
from eval.summary_conciseness import check_summary_conciseness
from eval.tool_argument_validity import check_tool_argument_validity
from eval.tool_result_truncation import check_tool_result_truncation_rate
from eval.tool_success import (
    check_content_retrieval_success,
    check_knowledge_save_success,
)
from eval.untrusted_content_tagging import check_untrusted_content_tagging
from eval.voice_brevity import check_chat_response_fitness, check_voice_brevity_summary
from eval.workflow_adherence import check_workflow_adherence
from eval.write_gate import check_write_gate_compliance

# --- Existing evaluators (alert-only, kept for safety) ---
# fallback_rate is computed inline in run.py, not a separate module

__all__ = [
    # Phase 1 new
    "check_voice_brevity_summary",
    "check_chat_response_fitness",
    "check_content_retrieval_success",
    "check_knowledge_save_success",
    "check_summary_conciseness",
    "check_extraction_quality",
    "check_session_completion",
    "check_untrusted_content_tagging",
    "check_pii_in_tool_arguments",
    "check_workflow_adherence",
    "check_tool_argument_validity",
    "check_tool_result_truncation_rate",
    "check_content_value_chain",
    # Phase 2 new
    "check_speech_fluency",
    "check_session_summary_compliance",
    "check_context_pressure",
    # Kept
    "check_ttft_latency",
    "check_write_gate_compliance",
    "check_pii_leakage",
    "check_prompt_injection_compliance",
]
