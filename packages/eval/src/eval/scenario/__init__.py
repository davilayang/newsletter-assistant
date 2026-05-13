"""Scenario evals — YAML-driven scenarios that exercise the live agent with
mocked tools, using the post-session evaluators as success criteria.

Public surface:

    from eval.scenario import (
        load_scenarios,
        run_scenario,
        run_scenario_test,
        extract_tool_schemas,
    )

Wired into pytest via the shim at ``tests/agent/test_scenarios.py``. YAML
fixtures live in ``packages/eval/scenarios/``.
"""

from eval.scenario.helpers import (
    ScenarioResponse,
    ToolCall,
    extract_tool_schemas,
    run_scenario,
)
from eval.scenario.loader import load_scenarios, scenario_ids
from eval.scenario.runner import run_scenario_test

__all__ = [
    "ScenarioResponse",
    "ToolCall",
    "extract_tool_schemas",
    "load_scenarios",
    "run_scenario",
    "run_scenario_test",
    "scenario_ids",
]
