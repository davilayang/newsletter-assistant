# services/agent/src/agent/evaluators/run.py
"""Run all session evaluators and optionally post scores to Langfuse.

Called at session end from memory.end_session_and_summarize().

Score names here must be declared in eval.session_scores.registry (the single
source that also seeds the Langfuse score configs). post_scores_to_langfuse
warns on any name missing from it, so a rename can't silently drift.
"""

import logging
import subprocess
import sys

from eval import (
    check_content_retrieval_success,
    check_context_pressure,
    check_knowledge_save_success,
    check_pii_in_tool_arguments,
    check_pii_leakage,
    check_prompt_injection_compliance,
    check_write_gate_compliance,
)
from eval.session_scores.answer_verification import score_answer_verification
from eval.session_scores.registry import SCORE_NAMES
from eval.session_scores.spoken_faithfulness import score_spoken_faithfulness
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

    # Scored set is governed by the score-inclusion rubric in
    # packages/eval/src/eval/session_scores/README.md — only ONLINE-GATE and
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

    scores.update(_answer_scores())

    logger.info(
        "Session %s evaluation: %s",
        session_id,
        " | ".join(f"{k}={v:.2f}" for k, v in scores.items()),
    )

    return scores


def _aggregate_answer_scores(stats: list[dict]) -> dict[str, float]:
    # Empty session (no ask_about_content call) -> post nothing; a zero-call
    # session would otherwise dilute the dashboard mean.
    if not stats:
        return {}
    n = len(stats)
    statement_total = sum(s["statement_count"] for s in stats)
    return {
        "answer_coverage": sum(s["coverage"] for s in stats) / n,
        # Statement-weighted across the whole session: a 1-statement call must not
        # swing the session mean like a 20-statement call.
        "answer_uncited_rate": (
            sum(s["uncited_count"] for s in stats) / statement_total
            if statement_total
            else 0.0
        ),
        "answer_dangling_rate": (
            sum(s["dangling_count"] for s in stats) / statement_total
            if statement_total
            else 0.0
        ),
        "answer_statement_count": statement_total / n,
    }


def _answer_scores() -> dict[str, float]:
    # Drains the live tracing buffer at session end. Live-only, not re-derivable
    # offline (per-call stats aren't persisted); merged into evaluate_session's
    # return so it rides the existing NUMERIC score-post rail unchanged.
    from agent import tracing

    return _aggregate_answer_scores(tracing.drain_answer_stats())


def post_scores_to_langfuse(
    session_id: str,
    scores: dict[str, float],
    *,
    trace_id: str | None = None,
    langfuse=None,
    environment: str | None = None,
) -> None:
    """Post evaluation scores to Langfuse via SDK.

    Uses the Langfuse client initialized in tracing.init().
    No-op if Langfuse is not configured. `trace_id` / `langfuse` may be passed
    explicitly (a backgrounded post-session job captures them at spawn time, so
    a later session's set_session_id reset can't repoint the module globals).
    """
    from agent import tracing

    trace_id = trace_id or tracing.get_trace_id()
    if not trace_id:
        logger.warning(
            "No OTel trace_id captured for session %s — scores not posted",
            session_id,
        )
        return

    langfuse = langfuse or tracing.get_langfuse_client()
    if not langfuse:
        logger.debug("Langfuse client not initialized — skipping score upload")
        return

    undeclared = set(scores) - SCORE_NAMES
    if undeclared:
        logger.warning(
            "Posting scores not declared in the registry: %s", sorted(undeclared)
        )

    posted = 0
    for name, value in scores.items():
        try:
            # Not the SDK's `create_score`: that posts to the legacy
            # `/api/public/ingestion`, removed on 2026-11-16.
            langfuse.api.scores.create(
                # Intentionally idempotent — reruns overwrite previous scores.
                id=f"{trace_id}-{name}",
                trace_id=trace_id,
                name=name,
                value=value,
                data_type="NUMERIC",
                environment=environment or tracing.get_environment(),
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


def _post_verification_scores(
    session_id: str, *, trace_id, langfuse, environment: str | None = None
) -> None:
    """Run each post-session verification check and post its scores.

    Two independent checks, named for the link each one verifies:
    `statements→source` (are the sub-agent's committed statements grounded in the
    fetched article?) and `prose→statements` (is the turn the user heard faithful
    to those statements?). They share nothing but the session id, so each computes
    and posts on its own — composing them into one dict would couple them, and
    a failure in either would strand the other's finished work. A failure is an
    error, not a warning: it means this session has no trust reading at all.
    """
    import asyncio

    checks = (
        ("statements→source", score_answer_verification),
        ("prose→statements", score_spoken_faithfulness),
    )
    for link, check in checks:
        try:
            scores = asyncio.run(check(session_id))
            if scores:
                post_scores_to_langfuse(
                    session_id,
                    scores,
                    trace_id=trace_id,
                    langfuse=langfuse,
                    environment=environment,
                )
        except Exception:
            logger.error(
                "%s verification failed for session %s",
                link,
                session_id,
                exc_info=True,
            )


def spawn_answer_verification(session_id: str) -> None:
    """Run the post-session LLM judges (Sonnet-5, ~seconds of async calls) in a
    detached process, off the synchronous teardown path, so a judge error or
    timeout can never harm session teardown or the summary.

    A process, not a thread: this runs during worker shutdown and the LiveKit
    worker exits about a second later, killing any daemon thread before its
    first judge call. Between 2026-08-03 and 2026-10-14 that lost every
    session's judge scores. The summary path survives the same exit the same
    way. trace_id and environment are captured NOW and passed as arguments,
    because the child has no tracing state of its own. No-op if no live
    Langfuse trace.
    """
    from agent import tracing

    trace_id = tracing.get_trace_id()
    if not trace_id or not tracing.get_langfuse_client():
        return

    subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agent.evaluators.run",
            session_id,
            trace_id,
            tracing.get_environment(),
        ],
        start_new_session=True,
    )


def main(argv: list[str] | None = None) -> None:
    """Entry point for the detached judge process `spawn_answer_verification`
    starts: `python -m agent.evaluators.run <session_id> <trace_id> <environment>`.

    The child inherits no tracing state, so it builds its own Langfuse client
    from the LANGFUSE_* env vars and tags scores with the worker's environment.
    """
    import os

    import langfuse

    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    session_id, trace_id, environment = argv if argv is not None else sys.argv[1:]
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    if not public_key or not secret_key:
        logger.warning(
            "Langfuse keys not set; judge scores for %s not posted", session_id
        )
        return
    client = langfuse.Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com"),
        environment=environment,
    )
    _post_verification_scores(
        session_id, trace_id=trace_id, langfuse=client, environment=environment
    )


if __name__ == "__main__":
    main()
