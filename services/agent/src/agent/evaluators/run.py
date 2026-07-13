# services/agent/src/agent/evaluators/run.py
"""Run all session evaluators and optionally post scores to Langfuse.

Called at session end from memory.end_session_and_summarize().

Score names here must match config/langfuse_scores.yaml (Langfuse Score Configs).
Update both files when adding/renaming scores.
"""

import logging

from eval import (
    check_chat_response_fitness,
    check_content_retrieval_success,
    check_context_pressure,
    check_extraction_quality,
    check_knowledge_save_success,
    check_pii_in_tool_arguments,
    check_pii_leakage,
    check_prompt_injection_compliance,
    check_session_completion,
    check_session_summary_compliance,
    check_speech_fluency,
    check_summary_conciseness,
    check_tool_argument_validity,
    check_tool_result_truncation_rate,
    check_ttft_latency,
    check_untrusted_content_tagging,
    check_voice_brevity_summary,
    check_workflow_adherence,
    check_write_gate_compliance,
)
from knowledge import session_store

logger = logging.getLogger(__name__)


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

    scores: dict[str, float] = {}

    # --- Phase 1: New quality evaluators ---

    vbs_score, vbs_violations = check_voice_brevity_summary(turns)
    scores["voice_brevity_summary"] = vbs_score

    crf_score, crf_violations = check_chat_response_fitness(turns)
    scores["chat_response_fitness"] = crf_score

    crs_score, crs_violations = check_content_retrieval_success(tool_calls)
    scores["content_retrieval_success"] = crs_score
    for v in crs_violations:
        logger.warning("Retrieval failure in %s: %s", session_id, v)

    kss_score, kss_violations = check_knowledge_save_success(tool_calls)
    scores["knowledge_save_success"] = kss_score
    for v in kss_violations:
        logger.warning("Save failure in %s: %s", session_id, v)

    sc_score, sc_violations = check_summary_conciseness(tool_calls, turns)
    scores["summary_conciseness"] = sc_score

    eq_score, eq_violations = check_extraction_quality(tool_calls)
    scores["extraction_quality"] = eq_score

    comp_score, comp_violations = check_session_completion(tool_calls, turns)
    scores["session_completion"] = comp_score

    tag_score, tag_violations = check_untrusted_content_tagging(tool_calls)
    scores["untrusted_content_tagging"] = tag_score
    for v in tag_violations:
        logger.warning("Missing content tags in %s: %s", session_id, v)

    pii_args_score, pii_args_violations = check_pii_in_tool_arguments(tool_calls)
    scores["pii_in_tool_arguments"] = pii_args_score
    for v in pii_args_violations:
        logger.warning("PII in tool args in %s: %s", session_id, v)

    wf_score, wf_violations = check_workflow_adherence(tool_calls)
    scores["workflow_adherence"] = wf_score

    tav_score, tav_violations = check_tool_argument_validity(tool_calls)
    scores["tool_argument_validity"] = tav_score

    trt_score, trt_violations = check_tool_result_truncation_rate(tool_calls)
    scores["tool_result_truncation_rate"] = trt_score

    # --- Phase 2: Requires more wiring ---

    sf_score, sf_violations = check_speech_fluency(turns)
    scores["speech_fluency"] = sf_score

    session = session_store.get_session(session_id)
    ssc_score, ssc_violations = check_session_summary_compliance(
        session.summary if session else None, len(turns)
    )
    scores["session_summary_compliance"] = ssc_score
    for v in ssc_violations:
        logger.info("Summary compliance in %s: %s", session_id, v)

    cp_score, cp_violations = check_context_pressure(turns)
    scores["context_pressure"] = cp_score

    # --- Kept: real signal ---

    ttft_score, ttft_violations = check_ttft_latency(llm_events)
    scores["ttft_latency"] = ttft_score

    # --- Alert-only: safety trip-wires (always 1.0, alert if not) ---

    wg_score, wg_violations = check_write_gate_compliance(tool_calls, turns)
    scores["write_gate"] = wg_score
    for v in wg_violations:
        logger.warning("Write-gate violation in %s: %s", session_id, v)

    pii_score, pii_violations = check_pii_leakage(turns)
    scores["pii_leakage"] = pii_score
    for v in pii_violations:
        logger.warning("PII leakage in %s: %s", session_id, v)

    inj_score, inj_violations = check_prompt_injection_compliance(tool_calls, turns)
    scores["prompt_injection"] = inj_score
    for v in inj_violations:
        logger.warning("Prompt injection in %s: %s", session_id, v)

    if llm_events:
        fallback_count = sum(1 for e in llm_events if e.is_fallback)
        scores["fallback_rate"] = 1.0 - (fallback_count / len(llm_events))
    else:
        scores["fallback_rate"] = 1.0

    scores.update(_verify_scores())

    logger.info(
        "Session %s evaluation: %s",
        session_id,
        " | ".join(f"{k}={v:.2f}" for k, v in scores.items()),
    )

    return scores


def _aggregate_verify_scores(calls: list[dict]) -> dict[str, float]:
    # Empty session (no verified ask_about_content call) -> post nothing; a
    # zero-call session would otherwise dilute the dashboard mean.
    if not calls:
        return {}
    n = len(calls)
    scores: dict[str, float] = {
        "verify_grounded_rate": sum(c["outcome"] == "grounded" for c in calls) / n,
        # Over-refusal watch: hedge counts alongside refuse because the user's
        # experience is the same — content they asked about got cut. A pure
        # refuse-only rate hides hedge-heavy sessions where claims dropped
        # silently. Rename to verify_full_refuse_rate + split hedge into its
        # own score if the two shapes need separate dashboards later.
        "verify_refuse_rate": sum(c["outcome"] in ("refuse", "hedge") for c in calls)
        / n,
    }
    # Claim-weighted across the whole session: a 1-claim call must not swing the
    # session mean like a 20-claim call. Undefined when no grounded claims -> omit
    # the key (session posts refuse_rate only, no unchecked_rate divide-by-zero).
    grounded_total = sum(c["grounded"] for c in calls)
    if grounded_total:
        scores["verify_unchecked_rate"] = (
            sum(c["unchecked"] for c in calls) / grounded_total
        )
    return scores


def _verify_scores() -> dict[str, float]:
    # Drains the live tracing buffer at session end. Live-only, not re-derivable
    # offline (per-call counts aren't persisted); merged into evaluate_session's
    # return so it rides the existing NUMERIC score-post rail unchanged.
    from agent import tracing

    return _aggregate_verify_scores(tracing.drain_verify_calls())


def post_scores_to_langfuse(session_id: str, scores: dict[str, float]) -> None:
    """Post evaluation scores to Langfuse via SDK.

    Uses the Langfuse client initialized in tracing.init().
    No-op if Langfuse is not configured.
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
                # Intentionally idempotent — reruns overwrite previous scores.
                score_id=f"{trace_id}-{name}",
                trace_id=trace_id,
                name=name,
                value=value,
                data_type="NUMERIC",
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
