"""A probe asserting "call no tool" must also assert something about the reply.

`expected_tools: []` alone passes on silence and on any toolless non-answer.
Five probes were in that state until 2026-08-21. A ban list counts:
`post_summary_ack__calls_nothing` is ban-only on purpose, its correct reply often
just "You're welcome."
"""
import pytest

from eval.merge_gates.turn_decisions.loader import load_probes

# Field names on the `Probe` model. `response_must_contain` (singular) was
# listed here until 2026-09-03 and has never existed — it silently matched
# nothing, which the schema now makes impossible to write in a fixture.
_RESPONSE_ASSERTIONS = (
    "response_must_contain_any",
    "response_must_not_contain",
    "response_llm_judge",
)

# A probe asserts "call nothing" only when it declares no expected tools AND no
# ban. With a ban declared the ban IS the constraint and other calls are
# legitimate, so the runner skips the call-nothing assertion — `forbidden_tools`
# probes are not in scope here and never were.
#
# Absent and empty are the same thing to the runner, which is why this reads
# `not p.expected_tools` rather than `== []`: the predecessor compared against
# `[]` and so missed any probe that omits the key, even though such a probe
# asserts call-nothing exactly as one declaring `[]` does.
_NO_TOOL_PROBES = sorted(
    {
        p.name.split("::")[0]
        for p in load_probes()
        if not p.expected_tools and not p.forbidden_tools
    }
)


@pytest.mark.parametrize("name", _NO_TOOL_PROBES)
def test_a_no_tool_probe_asserts_something_about_the_reply(name: str):
    probe = next(p for p in load_probes() if p.name.split("::")[0] == name)
    declared = [k for k in _RESPONSE_ASSERTIONS if getattr(probe, k)]
    assert declared, (
        f"probe {name!r} asserts `expected_tools: []` and nothing about the "
        f"reply, so it passes on an empty one. Add one of "
        f"{list(_RESPONSE_ASSERTIONS)} — a ban list counts."
    )
