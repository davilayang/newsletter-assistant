"""`check_expectations` — the verdict on a finished run_effects fixture run.

Every assertion the fixture opted into must pass, the run must have mocked every
tool the agent called, and a fixture that ran no assertions at all is rejected
rather than reported green.

Nine tests of the `selftest__` / `bug__` expect-failure lifecycles were deleted
here on 2026-09-12 along with the lifecycles themselves, when the last two
fixtures using them went: `selftest__tool_retry_count` duplicated
`test_run_effects_resilience.py::test_tool_retry_count_red_when_above_max`
exactly, and `bug__not_found_no_recovery` guarded a defect `turn_decisions`'
drill-down probes already cover.
"""

import pytest

from eval.merge_gates.run_effects.assertions._result import AssertionResult
from eval.merge_gates.run_effects.runner import check_expectations


def _fixture(name, **extra):
    return {"name": name, **extra}


def test_ordinary_fixture_must_pass_everything():
    fixture = _fixture("healthy_kp_queue")
    check_expectations(fixture, [AssertionResult(passed=True, name="a", detail="")])
    with pytest.raises(AssertionError, match="failed assertion"):
        check_expectations(
            fixture, [AssertionResult(passed=False, name="a", detail="x")]
        )


def test_fixture_with_no_assertions_at_all_is_rejected():
    with pytest.raises(AssertionError, match="ran no assertions"):
        check_expectations(_fixture("healthy_kp_queue"), [])


def test_mock_miss_is_recorded_as_a_failed_assertion_naming_the_call():
    """The miss must arrive as a normal check result carrying tool, args and call
    number — that is what turns a silent empty string into a one-line YAML fix."""
    from eval.merge_gates.run_effects.runner import (
        CapturedToolCall,
        mock_coverage_assertion,
    )

    clean = mock_coverage_assertion(
        [CapturedToolCall(name="recall", arguments={}, result="hits")]
    )
    assert clean.passed

    missed = mock_coverage_assertion(
        [
            CapturedToolCall(
                name="recall",
                arguments={"query": "collagen"},
                result="",
                mock_miss=True,
            )
        ]
    )
    assert not missed.passed
    assert "recall" in missed.detail and "collagen" in missed.detail


def test_a_declared_empty_result_is_not_a_mock_miss():
    """`result: ""` is how a fixture says it MEANT the tool to return nothing; two
    fixtures rely on it to prove the empty-result check still fires."""
    from eval.merge_gates.run_effects.runner import (
        CapturedToolCall,
        mock_coverage_assertion,
    )

    declared = mock_coverage_assertion(
        [CapturedToolCall(name="fetch_subscription_item", arguments={}, result="")]
    )
    assert declared.passed


def test_declared_mocks_that_never_fired_are_reported():
    """ "all 0 tool calls matched" is vacuously true. A fixture that bothered to write
    mock rules expects the agent to reach them; zero calls means the scenario never
    started, which is the same silent-nothing this whole check exists to catch."""
    from eval.merge_gates.run_effects.runner import mock_coverage_assertion

    unused = mock_coverage_assertion([], declared_tools=["fetch_subscription"])
    assert not unused.passed
    assert "fetch_subscription" in unused.detail

    # A fixture that declares no mocks at all has nothing to be missed.
    assert mock_coverage_assertion([], declared_tools=[]).passed
