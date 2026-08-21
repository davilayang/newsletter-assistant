"""A probe asserting "call no tool" must also assert something about the reply.

`expected_tools: []` on its own passes on silence, on a stall, and on any
toolless non-answer — it states what the agent must not do and nothing about
what it must. Five probes were in that state until 2026-08-21.

A ban list counts. `post_summary_no_auto_save` is deliberately ban-only: its
correct reply is often just "You're welcome.", so there is no content to
require.
"""

import pytest

from eval.merge_gates.turn_decisions.loader import load_probes

_RESPONSE_ASSERTIONS = (
    "response_must_contain",
    "response_must_contain_any",
    "response_must_not_contain",
    "response_llm_judge",
)

_NO_TOOL_PROBES = sorted(
    {p["name"].split("::")[0] for p in load_probes() if p.get("expected_tools") == []}
)


@pytest.mark.parametrize("name", _NO_TOOL_PROBES)
def test_a_no_tool_probe_asserts_something_about_the_reply(name: str):
    probe = next(p for p in load_probes() if p["name"].split("::")[0] == name)
    declared = [k for k in _RESPONSE_ASSERTIONS if probe.get(k)]
    assert declared, (
        f"probe {name!r} asserts `expected_tools: []` and nothing about the "
        f"reply, so it passes on an empty one. Add one of "
        f"{list(_RESPONSE_ASSERTIONS)} — a ban list counts."
    )
