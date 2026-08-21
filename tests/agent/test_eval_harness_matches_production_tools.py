"""The eval harness must offer the tools production registers.

`tests/agent/conftest.py`'s `all_tools` fixture is what every turn_decisions
probe hands the model. When it drifts from `agent._ALL_TOOLS`, probes measure a
different agent than production runs — and the drift is invisible, because both
sides keep passing.

It drifted: the harness omitted `list_subscription_sources` for months. Probes
could not call it, "it never fires in evals" read as evidence the tool was dead,
and it was nearly deleted on that basis. Two probes were also green while
asserting a one-step routing that production does not do, because the missing
tool was the one that made production take a second step.
"""

from agent.agent import _ALL_TOOLS


def _names(tools) -> set[str]:
    return {t.__name__ for t in tools}


def test_harness_tool_list_matches_production(all_tools):
    production = _names(_ALL_TOOLS)
    harness = _names(all_tools)
    assert harness == production, (
        f"eval harness tool list has drifted from production's _ALL_TOOLS.\n"
        f"  missing from harness: {sorted(production - harness)}\n"
        f"  extra in harness:     {sorted(harness - production)}\n"
        f"Probes measure whatever this fixture offers, so a tool absent here "
        f"can never be called — which reads as the tool being unused rather "
        f"than unreachable. Fix tests/agent/conftest.py, or if the divergence "
        f"is deliberate, say why here."
    )
