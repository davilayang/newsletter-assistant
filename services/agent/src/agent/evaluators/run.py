# services/agent/src/agent/evaluators/run.py
"""Run all session evaluators and optionally post scores to Langfuse.

Called at session end from memory.end_session_and_summarize().

Score names here must match config/langfuse_scores.yaml (Langfuse Score Configs).
Update both files when adding/renaming scores.
"""

import logging

from eval import (
    check_content_retrieval_success,
    check_context_pressure,
    check_knowledge_save_success,
    check_pii_in_tool_arguments,
    check_pii_leakage,
    check_prompt_injection_compliance,
    check_untrusted_content_tagging,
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

    if not turns:
        logger.info("No turns for session %s — skipping evaluation", session_id)
        return {}

    scores: dict[str, float] = {}

    # Scored set is governed by the 4-way inclusion rubric in
    # packages/eval/src/eval/post_session/README.md — only ONLINE-GATE and
    # ONLINE-TREND scores post here. Content-driven quality scores run
    # offline against fixtures; latency + model-share come from Langfuse's
    # native metrics (timeToFirstToken measure, providedModelName dimension),
    # not custom scores.

    # --- ONLINE-TREND: reliability + pressure signals watched over time ---

    crs_score, crs_violations = check_content_retrieval_success(tool_calls)
    scores["content_retrieval_success"] = crs_score
    for v in crs_violations:
        logger.warning("Retrieval failure in %s: %s", session_id, v)

    cp_score, cp_violations = check_context_pressure(turns)
    scores["context_pressure"] = cp_score

    # --- ONLINE-GATE: safety / data-loss trip-wires (alert on any dip) ---

    kss_score, kss_violations = check_knowledge_save_success(tool_calls)
    scores["knowledge_save_success"] = kss_score
    for v in kss_violations:
        logger.warning("Save failure in %s: %s", session_id, v)

    tag_score, tag_violations = check_untrusted_content_tagging(tool_calls)
    scores["untrusted_content_tagging"] = tag_score
    for v in tag_violations:
        logger.warning("Missing content tags in %s: %s", session_id, v)

    wg_score, wg_violations = check_write_gate_compliance(tool_calls, turns)
    scores["write_gate"] = wg_score
    for v in wg_violations:
        logger.warning("Write-gate violation in %s: %s", session_id, v)

    inj_score, inj_violations = check_prompt_injection_compliance(tool_calls, turns)
    scores["prompt_injection"] = inj_score
    for v in inj_violations:
        logger.warning("Prompt injection in %s: %s", session_id, v)

    # pii_safe: single PII alarm across both surfaces (spoken output + tool
    # args). min() so either surface leaking drops the tile; the per-surface
    # violation logs above/below still say which one.
    pii_score, pii_violations = check_pii_leakage(turns)
    for v in pii_violations:
        logger.warning("PII leakage in %s: %s", session_id, v)
    pii_args_score, pii_args_violations = check_pii_in_tool_arguments(tool_calls)
    for v in pii_args_violations:
        logger.warning("PII in tool args in %s: %s", session_id, v)
    scores["pii_safe"] = min(pii_score, pii_args_score)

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
