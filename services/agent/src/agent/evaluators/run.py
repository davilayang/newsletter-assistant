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


def _langfuse_request(path: str, method: str = "GET", data: dict | None = None):
    """Make an authenticated request to the Langfuse API.

    Returns parsed JSON response, or None on failure.
    """
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    host = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if not public_key or not secret_key:
        return None

    import base64

    auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    url = f"{host.rstrip('/')}{path}"

    payload = json.dumps(data).encode() if data else None
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Basic {auth}",
        },
        method=method,
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())
    except Exception:
        logger.debug("Langfuse API request failed: %s %s", method, path, exc_info=True)
        return None


def _find_trace_id(session_id: str) -> str | None:
    """Find the Langfuse trace ID by matching lk.room_name in recent traces."""
    data = _langfuse_request("/api/public/traces?limit=10&orderBy=timestamp.desc")
    if not data:
        return None

    for trace in data.get("data", []):
        # LiveKit stores room name in metadata as lk.room_name
        metadata = trace.get("metadata") or {}
        if isinstance(metadata, dict):
            room = metadata.get("lk.room_name", "")
            if session_id in room:
                return trace["id"]
    return None


def post_scores_to_langfuse(session_id: str, scores: dict[str, float]) -> None:
    """Post evaluation scores to Langfuse via REST API.

    Attempts to find the Langfuse trace for this session and attach scores.
    Falls back to posting scores with just sessionId if trace not found.

    Uses LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL
    from environment. No-op if keys are not set.
    """
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    if not public_key:
        logger.debug("Langfuse keys not set — skipping score upload")
        return

    # Try to find the trace ID for this session
    trace_id = _find_trace_id(session_id)
    if trace_id:
        logger.debug("Found Langfuse trace %s for session %s", trace_id, session_id)
    else:
        logger.debug("No Langfuse trace found for session %s", session_id)

    posted = 0
    for name, value in scores.items():
        body: dict = {
            "name": name,
            "value": value,
            "dataType": "NUMERIC",
            "comment": f"Auto-evaluated at session end ({session_id})",
        }
        if trace_id:
            body["traceId"] = trace_id

        result = _langfuse_request("/api/public/scores", method="POST", data=body)
        if result:
            posted += 1

    logger.info(
        "Posted %d/%d scores to Langfuse for session %s%s",
        posted,
        len(scores),
        session_id,
        f" (trace {trace_id})" if trace_id else "",
    )
