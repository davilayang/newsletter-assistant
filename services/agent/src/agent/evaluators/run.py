# services/agent/src/agent/evaluators/run.py
"""Run all session evaluators and optionally post scores to Langfuse.

Called at session end from memory.end_session_and_summarize().
"""

import json
import logging
import os
import urllib.request

from knowledge import session_store

from agent.evaluators import (
    check_duplicate_tool_calls,
    check_markdown_leakage,
    check_response_length,
    check_title_verbatim,
    check_ttft_latency,
    check_write_gate_compliance,
)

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

    logger.info(
        "Session %s evaluation: %s",
        session_id,
        " | ".join(f"{k}={v:.2f}" for k, v in scores.items()),
    )

    return scores


def post_scores_to_langfuse(session_id: str, scores: dict[str, float]) -> None:
    """Post evaluation scores to Langfuse via REST API.

    Uses LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL
    from environment. No-op if keys are not set.

    Scores are posted with the session_id as the trace name, since OTel
    traces don't have a 1:1 session mapping. Uses the Langfuse ingestion
    API to create score events.
    """
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    host = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if not public_key or not secret_key:
        logger.debug("Langfuse keys not set — skipping score upload")
        return

    import base64

    auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    url = f"{host.rstrip('/')}/api/public/ingestion"

    # Build batch of score events
    events = []
    for name, value in scores.items():
        events.append(
            {
                "id": f"{session_id}-{name}",
                "type": "score-create",
                "timestamp": None,
                "body": {
                    "name": name,
                    "value": value,
                    "dataType": "NUMERIC",
                    "comment": f"Auto-evaluated at session end ({session_id})",
                },
            }
        )

    if not events:
        return

    payload = json.dumps({"batch": events}).encode()
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Basic {auth}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            logger.info(
                "Posted %d scores to Langfuse for session %s (status %d)",
                len(events),
                session_id,
                resp.status,
            )
    except Exception:
        logger.warning(
            "Failed to post scores to Langfuse for session %s",
            session_id,
            exc_info=True,
        )
