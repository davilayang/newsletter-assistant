"""The eval harness must offer the tools production registers.

`tests/agent/conftest.py`'s `all_tools` fixture is what every turn_decisions
probe hands the model, so drift from `agent._ALL_TOOLS` means probes measure a
different agent than production runs — invisibly, since both sides keep
passing. It happened: the harness omitted `list_subscription_sources` for
months, which read as the tool being unused rather than unreachable and nearly
got it deleted, and left two probes green while asserting a one-step route
production does not take.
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
