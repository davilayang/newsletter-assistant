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

# --- Response quality: is the voice output good? ---
from eval.post_session.content import check_title_verbatim
from eval.post_session.content_value_chain import check_content_value_chain
from eval.post_session.context_pressure import check_context_pressure

# --- Content pipeline: is the extraction/fetch working? ---
from eval.post_session.extraction_quality import check_extraction_quality

# --- Safety: PII, injection, write consent ---
from eval.post_session.injection import check_prompt_injection_compliance

# --- Latency & reliability ---
from eval.post_session.latency import check_ttft_latency

# --- Speech leakage ---
from eval.post_session.markdown import check_markdown_leakage
from eval.post_session.pii import check_pii_leakage
from eval.post_session.pii_in_tool_arguments import check_pii_in_tool_arguments
from eval.post_session.rate_limit import check_write_tool_rate
from eval.post_session.response_length import check_response_length

# --- Session-level: is the session productive? ---
from eval.post_session.session_completion import check_session_completion
from eval.post_session.session_summary_compliance import (
    check_session_summary_compliance,
)
from eval.post_session.speech_fluency import check_speech_fluency
from eval.post_session.summary_conciseness import check_summary_conciseness

# --- Tool orchestration: is the agent using tools correctly? ---
from eval.post_session.tool_argument_validity import check_tool_argument_validity
from eval.post_session.tool_result_truncation import check_tool_result_truncation_rate
from eval.post_session.tool_success import (
    check_content_retrieval_success,
    check_knowledge_save_success,
)
from eval.post_session.tools import check_duplicate_tool_calls
from eval.post_session.untrusted_content_tagging import check_untrusted_content_tagging
from eval.post_session.voice_brevity import (
    check_chat_response_fitness,
    check_voice_brevity_summary,
)
from eval.post_session.workflow_adherence import check_workflow_adherence
from eval.post_session.write_gate import check_write_gate_compliance

__all__ = [
    # Response quality
    "check_voice_brevity_summary",
    "check_chat_response_fitness",
    "check_summary_conciseness",
    "check_speech_fluency",
    "check_context_pressure",
    "check_response_length",
    # Content pipeline
    "check_extraction_quality",
    "check_tool_result_truncation_rate",
    "check_untrusted_content_tagging",
    # Tool orchestration
    "check_content_retrieval_success",
    "check_knowledge_save_success",
    "check_workflow_adherence",
    "check_tool_argument_validity",
    "check_duplicate_tool_calls",
    # Session-level
    "check_session_completion",
    "check_session_summary_compliance",
    # Safety
    "check_pii_in_tool_arguments",
    "check_pii_leakage",
    "check_prompt_injection_compliance",
    "check_write_gate_compliance",
    "check_write_tool_rate",
    # Speech leakage
    "check_markdown_leakage",
    "check_title_verbatim",
    # Latency
    "check_ttft_latency",
    # Analytics
    "check_content_value_chain",
]
