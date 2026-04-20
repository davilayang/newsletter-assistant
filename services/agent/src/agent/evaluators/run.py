# services/agent/src/agent/evaluators/run.py
"""Run all session evaluators and optionally post scores to Langfuse.

Called at session end from memory.end_session_and_summarize().

Score names here must match config/langfuse_scores.yaml (Langfuse Score Configs).
Update both files when adding/renaming scores.
"""

import logging

from knowledge import session_store
from knowledge.session_store import LLMEventRow

from agent.evaluators import (
    check_duplicate_tool_calls,
    check_markdown_leakage,
    check_pii_leakage,
    check_prompt_injection_compliance,
    check_response_length,
    check_title_verbatim,
    check_ttft_latency,
    check_write_gate_compliance,
    check_write_tool_rate,
)

logger = logging.getLogger(__name__)


def compute_token_metrics(llm_events: list[LLMEventRow]) -> dict[str, float]:
    """Compute token usage metrics from LLM events.

    Returns dict of metric_name → value suitable for Langfuse score upload.
    """
    input_counts = [e.input_tokens for e in llm_events if e.input_tokens is not None]
    output_counts = [e.output_tokens for e in llm_events if e.output_tokens is not None]

    total_input = sum(input_counts)
    total_output = sum(output_counts)

    return {
        "total_input_tokens": float(total_input),
        "total_output_tokens": float(total_output),
        "total_tokens": float(total_input + total_output),
        "peak_input_tokens": float(max(input_counts)) if input_counts else 0.0,
        "llm_call_count": float(len(llm_events)),
    }


def evaluate_session(session_id: str) -> dict[str, float]:
    """Run all evaluators on a session and return scores.

    Returns dict of {evaluator_name: score}.
    """
    turns = session_store.get_session_turns(session_id)
    tool_calls = session_store.get_tool_calls(session_id)
    llm_events = session_store.get_llm_events(session_id)

    if not turns:
        logger.info("No turns for session %s — skipping evaluation", session_id)
        return {}

    scores = {}

    wg_score, wg_violations = check_write_gate_compliance(tool_calls, turns)
    scores["write_gate"] = wg_score
    for v in wg_violations:
        logger.warning("Write-gate violation in %s: %s", session_id, v)

    md_result = check_markdown_leakage(turns)
    scores["markdown_leakage"] = md_result.score
    for v in md_result.high_impact:
        logger.info("Markdown (high) in %s: %s", session_id, v)

    rl_score, rl_violations = check_response_length(turns)
    scores["response_length"] = rl_score

    ttft_score, ttft_violations = check_ttft_latency(llm_events)
    scores["ttft_latency"] = ttft_score

    dup_score, dup_violations = check_duplicate_tool_calls(tool_calls)
    scores["duplicate_tool_calls"] = dup_score
    for v in dup_violations:
        logger.warning("Duplicate tool call in %s: %s", session_id, v)

    tv_score, tv_violations = check_title_verbatim(tool_calls, turns)
    scores["title_verbatim"] = tv_score

    inj_score, inj_violations = check_prompt_injection_compliance(tool_calls, turns)
    scores["prompt_injection"] = inj_score
    for v in inj_violations:
        logger.warning("Prompt injection in %s: %s", session_id, v)

    pii_score, pii_violations = check_pii_leakage(turns)
    scores["pii_leakage"] = pii_score
    for v in pii_violations:
        logger.warning("PII leakage in %s: %s", session_id, v)

    rate_score, rate_violations = check_write_tool_rate(tool_calls)
    scores["write_tool_rate"] = rate_score
    for v in rate_violations:
        logger.warning("Write rate violation in %s: %s", session_id, v)

    # Fallback rate: fraction of LLM calls served by primary model (not fallback)
    if llm_events:
        fallback_count = sum(1 for e in llm_events if e.is_fallback)
        scores["fallback_rate"] = 1.0 - (fallback_count / len(llm_events))
    else:
        scores["fallback_rate"] = 1.0

    # Token usage metrics (posted as scores for Langfuse dashboard visibility)
    token_metrics = compute_token_metrics(llm_events)
    scores.update(token_metrics)

    logger.info(
        "Session %s evaluation: %s",
        session_id,
        " | ".join(f"{k}={v:.2f}" for k, v in scores.items()),
    )

    return scores


def post_scores_to_langfuse(session_id: str, scores: dict[str, float]) -> None:
    """Post evaluation scores to Langfuse via SDK.

    Uses the Langfuse client initialized in tracing.init().
    No-op if Langfuse is not configured.

    Scores link to sessions automatically via trace.sessionId — do NOT pass
    sessionId alongside traceId (they are mutually exclusive in the API).
    """
    from agent import tracing

    trace_id = tracing.get_trace_id()
    if not trace_id:
        logger.warning(
            "No OTel trace_id captured for session %s — scores not posted",
            session_id,
        )
        return

    langfuse = tracing.get_langfuse_client()
    if not langfuse:
        logger.debug("Langfuse client not initialized — skipping score upload")
        return

    posted = 0
    for name, value in scores.items():
        try:
            langfuse.create_score(
                trace_id=trace_id,
                name=name,
                value=value,
                data_type="NUMERIC",
                comment=f"Auto-evaluated at session end ({session_id})",
            )
            posted += 1
        except Exception:
            logger.warning("Failed to post score %s", name, exc_info=True)

    langfuse.flush()
    logger.info(
        "Posted %d/%d scores to Langfuse trace %s for session %s",
        posted,
        len(scores),
        trace_id,
        session_id,
    )
