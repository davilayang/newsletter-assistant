# Round-trip test for the merge-gate tracing surface against Langfuse Cloud.
#
# Its own module, and so its own xdist worker under `poe test-tracing-e2e`:
# `tracing.init_for_eval` and the production `tracing.init` both install the
# process-global client and tracer provider, so they cannot share a process.
# Wired the way tests/agent/conftest.py wires a gate run.

import uuid

import pytest

from agent import tracing
from eval._shared import run_context

from tests.agent.test_tracing_e2e import (
    ENVIRONMENT,
    _named,
    _observations,
    _poll,
    langfuse_rest,  # noqa: F401
)

pytestmark = pytest.mark.langfuse_e2e


def test_gate_run_lands_as_one_session_with_a_gate_pass_per_probe(
    langfuse_rest,  # noqa: F811
):
    run_id = f"e2e-{uuid.uuid4()}"
    tracing.init_for_eval(
        run_id, ENVIRONMENT, trace_name_provider=run_context.current_trace_name
    )
    run_context.register_score_sink(tracing.post_eval_score)

    with run_context.probe_trace("e2e_probe") as probe:
        pass

    rows = _observations(langfuse_rest, run_id, lambda rows: _named(rows, "e2e_probe"))
    (root,) = _named(rows, "e2e_probe")
    assert root["traceId"] == probe.trace_id
    assert root["traceName"] == "e2e_probe"
    assert root["environment"] == ENVIRONMENT

    score_id = f"{probe.trace_id}-gate_pass"
    scores = _poll(langfuse_rest, "/api/public/v3/scores", {"id": score_id}, bool)
    assert [(s["name"], s["value"], s["environment"]) for s in scores] == [
        ("gate_pass", 1.0, ENVIRONMENT)
    ]
