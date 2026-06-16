# tests/agent/test_scenarios.py
"""Pytest entry point for the DeepEval scenario harness.

The actual runner + loader live in ``packages/eval/src/eval/scenario/``;
YAML fixtures live in ``packages/eval/scenarios/``. This file is a thin
shim that adapts those into a parametrised pytest test so pytest auto-
discovery keeps working.

Run:
    uv run poe test-eval                          # all scenarios
    uv run poe test-eval-one newsletter_name      # by name (substring match)
    uv run poe test-eval-one stt                  # all STT scenarios

Requires: EVAL_MODEL + EVAL_API_KEY (configure in .env.eval).
"""

import os

import pytest

# Skip module entirely if eval config is missing — avoids collecting
# scenarios as skipped tests on plain `uv run poe test`.
if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
    pytest.skip(
        "EVAL_MODEL or EVAL_API_KEY not set (configure in .env.eval)",
        allow_module_level=True,
    )

from eval.scenario import load_scenarios, run_scenario_test, scenario_ids  # noqa: E402

pytestmark = [pytest.mark.eval]

_ALL_SCENARIOS = load_scenarios()


def _parametrize_with_xfail(scenarios: list[dict]) -> list:
    """Wrap each scenario in a pytest.param so YAML ``xfail`` propagates as pytest mark."""
    params = []
    for scenario in scenarios:
        marks = []
        xfail_reason = scenario.get("xfail")
        if xfail_reason:
            marks.append(pytest.mark.xfail(reason=xfail_reason, strict=False))
        params.append(pytest.param(scenario, marks=marks))
    return params


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    _parametrize_with_xfail(_ALL_SCENARIOS),
    ids=scenario_ids(_ALL_SCENARIOS),
)
async def test_scenario(scenario: dict, system_prompt: str, all_tools: list):
    """Run one YAML-defined scenario through the eval runner."""
    await run_scenario_test(scenario, system_prompt, all_tools)
