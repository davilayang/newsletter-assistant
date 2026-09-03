"""Unit tests for `eval.merge_gates.turn_decisions.loader`.

Covers the key allowlist and the `tier` field. Both exist because a probe key
nothing reads used to load silently: the probe kept running with whatever
constraint its author believed they had written, and reported green.
"""

from pathlib import Path

import _pytest.outcomes
import pytest

from eval.merge_gates.turn_decisions import runner as runner_mod
from eval.merge_gates.turn_decisions.helpers import LlmProbeResponse
from eval.merge_gates.turn_decisions.loader import load_probes, probe_tier
from eval.merge_gates.turn_decisions.runner import run_turn_decisions_test


def _failing_probe(**extra):
    """A probe that cannot pass against `_no_tool_calls`: it demands a tool call."""
    return {
        "name": "demands_recall",
        "turns": [{"role": "user", "content": "hi"}],
        "expected_tools": ["recall"],
        **extra,
    }


@pytest.fixture
def _no_tool_calls(monkeypatch):
    """Stub the LLM boundary: a turn that says something and calls nothing."""

    async def _stub(**_kwargs):
        return LlmProbeResponse(text="I said something.", tool_calls=[])

    monkeypatch.setattr(runner_mod, "run_turn_decisions", _stub)


_MINIMAL_PROBE = (
    "- name: alpha\n"
    "  dimension: tool_selection\n"
    "  description: minimal\n"
    "  turns:\n"
    "    - role: user\n"
    "      content: 'hi'\n"
)


def test_unknown_probe_key_is_rejected(tmp_path: Path):
    (tmp_path / "a.yaml").write_text(_MINIMAL_PROBE + "  expcted_tools: ['recall']\n")

    with pytest.raises(ValueError) as exc:
        load_probes(tmp_path)

    assert "expcted_tools" in str(exc.value)


def test_every_shipped_probe_declares_only_known_keys():
    """The allowlist must accept the whole live corpus.

    This is the regression guard for the allowlist itself: it is derived from
    what `runner.py` reads, and a key in use that was missed from it would take
    the entire merge gate down at collection time rather than failing one probe.
    """
    probes = load_probes()
    assert probes, "expected the shipped fixtures to load"


async def test_observe_tier_failure_does_not_fail_the_run(_no_tool_calls):
    """`tier: observe` reports the failure without blocking the merge gate."""
    with pytest.raises(_pytest.outcomes.XFailed):
        await run_turn_decisions_test(_failing_probe(tier="observe"), "sys", [])


@pytest.mark.parametrize("extra", [{}, {"tier": "gate"}], ids=["absent", "explicit"])
async def test_gate_tier_failure_still_fails_the_run(_no_tool_calls, extra):
    """A probe with no `tier` must behave exactly as `tier: gate`.

    This is the guard on the `observe` change: 41 shipped probes declare no
    tier, and if the default drifted to non-blocking the whole merge gate would
    go quietly advisory while still reporting green.
    """
    with pytest.raises(AssertionError):
        await run_turn_decisions_test(_failing_probe(**extra), "sys", [])


async def test_quarantine_wins_over_tier(_no_tool_calls):
    """A quarantined probe does not run, whatever its tier says.

    Deliberately not a load-time error. Quarantine means the probe is not
    executed, so its tier has nothing to apply to — and rejecting the pair
    would force an unrelated edit every time an observe-tier probe has to be
    quarantined.
    """
    with pytest.raises(_pytest.outcomes.Skipped):
        await run_turn_decisions_test(
            _failing_probe(tier="observe", quarantine="broken input"), "sys", []
        )


def test_unknown_tier_value_is_rejected():
    """`tier: observed` must not read as `observe` and silently gate."""
    with pytest.raises(ValueError, match="tier must be"):
        probe_tier({"name": "p", "tier": "observed"})


def test_bad_tier_is_rejected_at_load_even_when_quarantined(tmp_path: Path):
    """Schema is checked at load; quarantine defers execution, not validation.

    The runner skips a quarantined probe before reading its tier, so validating
    only at run time lets a quarantined probe carry a broken tier indefinitely
    and fail the day someone un-quarantines it — the same silent-until-later
    shape the key allowlist exists to prevent.
    """
    (tmp_path / "a.yaml").write_text(
        _MINIMAL_PROBE + "  tier: observed\n  quarantine: temporarily broken\n"
    )

    with pytest.raises(ValueError, match="tier must be"):
        load_probes(tmp_path)
