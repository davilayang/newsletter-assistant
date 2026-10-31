# Round-trip tests for the voice agent's tracing surfaces against Langfuse Cloud.
#
# Each test drives one surface through its public function, flushes, and reads
# the result back over plain REST. The unit tests in test_tracing.py mock the
# SDK, and every write path here swallows its errors into a warning, so a
# broken surface only shows up as data that never arrives. Readback uses httpx
# rather than the SDK so an SDK bump cannot break the writer and the reader
# together.
#
# Opt-in: marked `langfuse_e2e` (excluded from `poe test`) and run by
# `poe test-tracing-e2e`. Writes to whatever project the LANGFUSE_* keys name,
# under environment `e2e`, one fresh session id per test.

import json
import os
import time
import uuid

from types import SimpleNamespace

import httpx
import pytest

from agent import tracing
from agent.evaluators.run import post_scores_to_langfuse
from opentelemetry import trace as otel_trace

pytestmark = pytest.mark.langfuse_e2e

ENVIRONMENT = "e2e"
# Cloud v4 delays data from exporters that omit the ingestion-version header by
# up to 15 minutes; anything slower than this is that defect, not flakiness.
READBACK_TIMEOUT_S = 30


RATE_LIMIT_CEILING_S = 300


def _require_keys() -> None:
    missing = [
        v for v in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY") if not os.getenv(v)
    ]
    if not missing:
        return
    reason = f"{' + '.join(missing)} not set (configure in .env.eval)"
    if os.getenv("EVAL_GATE_REQUIRED"):
        raise RuntimeError(f"tracing e2e was requested but cannot run: {reason}")
    pytest.skip(reason, allow_module_level=True)


@pytest.fixture(scope="module")
def langfuse_rest():
    """REST client for readback only; shared with the eval-surface module."""
    _require_keys()
    with httpx.Client(
        base_url=os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com"),
        auth=(os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"]),
        timeout=20,
    ) as client:
        yield client


@pytest.fixture(scope="module")
def production_tracing(langfuse_rest):
    os.environ["LANGFUSE_TRACING_ENVIRONMENT"] = ENVIRONMENT
    tracing.init()
    assert tracing.get_langfuse_client() is not None
    yield
    tracing.force_flush()


@pytest.fixture
def session_id(production_tracing) -> str:
    sid = f"e2e-{uuid.uuid4()}"
    tracing.set_session_id(sid)
    return sid


def _poll(client: httpx.Client, path: str, params: dict, done) -> list[dict]:
    """GET until `done(rows)` holds or the timeout passes; returns the last rows.

    A 429 waits and retries without spending the timeout: the read API's rate
    limit says nothing about how fast the write landed. Rate-limit waits are
    capped at RATE_LIMIT_CEILING_S in total, so a sustained 429 fails the run
    instead of hanging it.
    """
    deadline = time.monotonic() + READBACK_TIMEOUT_S
    throttled = 0.0
    while True:
        response = client.get(path, params=params)
        if response.status_code == 429:
            wait = float(response.headers.get("retry-after", 10))
            throttled += wait
            assert throttled <= RATE_LIMIT_CEILING_S, f"read API still 429 on {path}"
            deadline += wait
            time.sleep(wait)
            continue
        response.raise_for_status()
        rows = response.json()["data"]
        if done(rows) or time.monotonic() > deadline:
            return rows
        time.sleep(5)


def _observations(client: httpx.Client, session_id: str, done) -> list[dict]:
    session_filter = [
        {"type": "string", "column": "sessionId", "operator": "=", "value": session_id}
    ]
    return _poll(
        client,
        "/api/public/v2/observations",
        {
            "filter": json.dumps(session_filter),
            "fields": "core,basic,io,metadata,trace_context",
            "limit": 100,
        },
        done,
    )


def _named(rows: list[dict], name: str) -> list[dict]:
    return [r for r in rows if r.get("name") == name]


def _ready(rows: list[dict], name: str) -> bool:
    """A row can be listed before its input/output are; wait for those too."""
    return any(r.get("input") or r.get("output") for r in _named(rows, name))


def test_turn_traces_land_as_one_root_per_turn(langfuse_rest, session_id):
    tracing.emit_turn_trace(role="user", content="what does the piece argue?")
    tracing.emit_turn_trace(role="assistant", content="It argues for smaller models.")
    tracing.emit_turn_trace(role="user", content="and the evidence?")
    tracing.emit_turn_trace(role="assistant", content="Two benchmarks.")
    tracing.force_flush()

    rows = _observations(
        langfuse_rest,
        session_id,
        lambda rows: _ready(rows, "session_turn_001")
        and _ready(rows, "session_turn_002"),
    )

    first, second = _named(rows, "session_turn_001"), _named(rows, "session_turn_002")
    assert len(first) == 1 and len(second) == 1, [r.get("name") for r in rows]
    turn = first[0]
    # Not `parentObservationId is None`: a root minted from `trace_context`
    # carries the SDK's synthetic remote parent, and Langfuse marks it a root.
    assert turn["isRootObservation"] is True
    assert turn["traceName"] == "session_turn_001"
    assert turn["traceId"] != second[0]["traceId"]
    assert "smaller models" in turn["output"]
    assert "what does the piece argue" in turn["input"]
    assert turn["sessionId"] == session_id
    assert turn["userId"] == tracing._USER_ID
    assert turn["environment"] == ENVIRONMENT
    assert turn["release"] == tracing._app_version


def test_sub_agent_call_nests_under_its_turn_as_a_generation(langfuse_rest, session_id):
    tracing.emit_turn_trace(role="user", content="summarise it")
    tracing.add_llm_call_observation(
        name="llm:e2e_probe",
        instruction="Summarise.",
        content="source text",
        output="a summary",
        model="llm/openai/gpt-4.1-mini",
        input_tokens=120,
        output_tokens=30,
    )
    tracing.emit_turn_trace(role="assistant", content="Here is the summary.")
    tracing.force_flush()

    rows = _observations(
        langfuse_rest,
        session_id,
        lambda rows: _ready(rows, "session_turn_001") and _ready(rows, "llm:e2e_probe"),
    )

    (turn,) = _named(rows, "session_turn_001")
    (call,) = _named(rows, "llm:e2e_probe")
    assert call["parentObservationId"] == turn["id"]
    assert call["traceId"] == turn["traceId"]
    assert call["type"] == "GENERATION"
    assert call["sessionId"] == session_id
    assert call["environment"] == ENVIRONMENT
    assert "a summary" in call["output"]


def test_answer_statements_land_beside_the_turn_and_stats_stay_buffered(
    langfuse_rest, session_id
):
    statement = SimpleNamespace(text="It cites two benchmarks.", cited_indices=[3])
    stats = {"statement_count": 1, "out_of_range_rate": 0.0}
    tracing.emit_turn_trace(role="user", content="what's the evidence?")
    tracing.buffer_answer_stats(stats, SimpleNamespace(statements=[statement]))
    tracing.emit_turn_trace(role="assistant", content="Two benchmarks.")
    tracing.force_flush()

    rows = _observations(
        langfuse_rest,
        session_id,
        lambda rows: _ready(rows, "session_turn_001")
        and _ready(rows, "ask_about_content_statements"),
    )

    (turn,) = _named(rows, "session_turn_001")
    (statements,) = _named(rows, "ask_about_content_statements")
    assert statements["parentObservationId"] == turn["id"]
    assert "two benchmarks" in statements["output"]
    assert "statement_count" in json.dumps(statements["metadata"])
    assert tracing.drain_answer_stats() == [stats]


def test_unanswered_last_user_turn_lands_at_session_end(langfuse_rest, session_id):
    tracing.emit_turn_trace(role="user", content="one more thing before I go")
    tracing.flush_pending()
    tracing.force_flush()

    rows = _observations(
        langfuse_rest, session_id, lambda rows: _ready(rows, "session_turn_001")
    )

    (turn,) = _named(rows, "session_turn_001")
    assert "one more thing" in turn["input"]
    assert turn["output"] in (None, "", "null")


def test_livekit_spans_pass_the_export_filter_with_session_and_environment(
    langfuse_rest, session_id
):
    tracer = otel_trace.get_tracer("livekit-agents")
    with tracer.start_as_current_span("agent_turn"):
        with tracer.start_as_current_span("tts_request"):
            pass
    tracing.force_flush()

    rows = _observations(
        langfuse_rest, session_id, lambda rows: _named(rows, "agent_turn")
    )

    (turn,) = _named(rows, "agent_turn")
    assert turn["traceName"] == "voice_session"
    assert turn["userId"] == tracing._USER_ID
    assert turn["environment"] == ENVIRONMENT
    assert turn["release"] == tracing._app_version
    assert not _named(rows, "tts_request")


def test_session_scores_land_once_per_id_with_environment(langfuse_rest, session_id):
    tracing.emit_turn_trace(role="user", content="save that")
    tracing.emit_turn_trace(role="assistant", content="Saved.")
    trace_id = tracing.snapshot_current_turn_trace_id()
    tracing.force_flush()

    scores = {"write_gate": 1.0, "context_pressure": 0.25}
    post_scores_to_langfuse(session_id, scores, trace_id=trace_id)
    post_scores_to_langfuse(session_id, scores, trace_id=trace_id)

    ids = ",".join(f"{trace_id}-{name}" for name in scores)
    rows = _poll(
        langfuse_rest,
        "/api/public/v3/scores",
        {"id": ids},
        lambda rows: len(rows) >= len(scores),
    )

    assert sorted(r["id"] for r in rows) == sorted(ids.split(","))
    assert {r["name"]: r["value"] for r in rows} == scores
    assert {r["environment"] for r in rows} == {ENVIRONMENT}
