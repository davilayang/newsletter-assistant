"""`check_expectations` — the three fixture lifecycles the run_effects gate has.

A positive fixture must pass everything. A `selftest__` fixture proves an
assertion can still fire, so it must fail something, forever. A `bug__` fixture
reproduces an open bug and passes only while the agent is still broken — when its
bug is fixed the gate must say so, not report a broken test.
"""

import pytest

from eval.merge_gates.run_effects.assertions._result import AssertionResult
from eval.merge_gates.run_effects.runner import check_expectations


def _fixture(name, **extra):
    return {"name": name, **extra}


def test_bug_fixture_fails_when_the_assertion_it_reproduces_starts_passing():
    """The bug being fixed is the point — the gate has to name it as such, and
    point at the tracker, or the red reads as a broken test."""
    fixture = _fixture(
        "bug__confabulated_denial",
        reproduces_failure="tool_retry_count",
        tracker="https://example.invalid/bug-1",
    )
    assertions = [
        AssertionResult(passed=True, name="tool_retry_count", detail=""),
        AssertionResult(passed=True, name="ended_at_populated", detail=""),
    ]
    with pytest.raises(AssertionError) as exc:
        check_expectations(fixture, assertions)
    assert "tool_retry_count" in str(exc.value)
    assert "https://example.invalid/bug-1" in str(exc.value)


def test_bug_fixture_is_not_satisfied_by_an_unrelated_failure():
    """The defect this guards: accepting ANY failure lets a bug fixture stay green
    on a drifted, unrelated assertion long after its own bug was fixed."""
    fixture = _fixture(
        "bug__what_stuck_close",
        reproduces_failure="response_must_not_contain",
        tracker="https://example.invalid/bug-3",
    )
    assertions = [
        AssertionResult(passed=True, name="response_must_not_contain", detail=""),
        AssertionResult(passed=False, name="ttft_p90_under_ms", detail="slow"),
    ]
    with pytest.raises(AssertionError, match="may be fixed"):
        check_expectations(fixture, assertions)


def test_bug_fixture_passes_while_its_own_assertion_still_fails():
    fixture = _fixture(
        "bug__stale_anchor_recap",
        reproduces_failure="no_unsolicited_recap",
        tracker="https://example.invalid/bug-4",
    )
    check_expectations(
        fixture,
        [AssertionResult(passed=False, name="no_unsolicited_recap", detail="recapped")],
    )


def test_bug_fixture_without_a_named_assertion_is_rejected():
    with pytest.raises(AssertionError, match="reproduces_failure"):
        check_expectations(
            _fixture("bug__unpinned"),
            [AssertionResult(passed=False, name="anything", detail="")],
        )


def test_selftest_fixture_passes_while_its_named_assertion_fails():
    fixture = _fixture(
        "selftest__tool_result_non_empty", reproduces_failure="tool_result_non_empty"
    )
    check_expectations(
        fixture,
        [AssertionResult(passed=False, name="tool_result_non_empty", detail="")],
    )
    with pytest.raises(AssertionError, match="stopped detecting"):
        check_expectations(
            fixture,
            [AssertionResult(passed=True, name="tool_result_non_empty", detail="")],
        )


def test_ordinary_fixture_must_pass_everything():
    fixture = _fixture("healthy_kp_queue")
    check_expectations(fixture, [AssertionResult(passed=True, name="a", detail="")])
    with pytest.raises(AssertionError, match="failed assertion"):
        check_expectations(
            fixture, [AssertionResult(passed=False, name="a", detail="x")]
        )


def test_bug_fixture_rejects_a_failure_outside_the_one_it_reproduces():
    """An unrelated failure alongside the reproduced one masks a regression — and
    is how a broken mock kept two fixtures green while their turn never ran."""
    fixture = _fixture(
        "bug__confabulated_denial",
        reproduces_failure="tool_retry_count",
        tracker="https://example.invalid/bug-1",
    )
    with pytest.raises(AssertionError, match="unrelated"):
        check_expectations(
            fixture,
            [
                AssertionResult(
                    passed=False, name="tool_retry_count", detail="skipped"
                ),
                AssertionResult(
                    passed=False, name="tool_result_non_empty", detail="empty"
                ),
            ],
        )


def test_unknown_reproduces_failure_name_is_a_fixture_error_not_a_fixed_bug():
    """A typo'd assertion name would otherwise read as 'the bug is fixed'."""
    fixture = _fixture(
        "bug__typo", reproduces_failure="tool_retry_kount", tracker="https://x.invalid"
    )
    with pytest.raises(AssertionError, match="declares an assertion that did not run"):
        check_expectations(
            fixture, [AssertionResult(passed=False, name="tool_retry_count", detail="")]
        )


def test_selftest_must_fail_the_assertion_it_is_named_for():
    """Same pin as bug__: any-failure lets a self-test go green on a sibling break."""
    fixture = _fixture(
        "selftest__tool_result_non_empty", reproduces_failure="tool_result_non_empty"
    )
    with pytest.raises(AssertionError, match="stopped detecting"):
        check_expectations(
            fixture,
            [
                AssertionResult(passed=True, name="tool_result_non_empty", detail=""),
                AssertionResult(passed=False, name="ended_at_populated", detail="null"),
            ],
        )


def test_fixture_with_no_assertions_at_all_is_rejected():
    with pytest.raises(AssertionError, match="ran no assertions"):
        check_expectations(_fixture("healthy_kp_queue"), [])


def test_an_unmocked_tool_call_fails_even_a_fixture_that_expects_failure():
    """A bug__ fixture is SATISFIED by a failing assertion, so a mock miss landing as
    one could become the very failure that makes it pass. The miss has to end the
    run's verdict on its own, whatever the fixture's lifecycle."""
    fixture = _fixture(
        "bug__what_stuck_close",
        reproduces_failure="all_tool_calls_mocked",
        tracker="https://example.invalid/bug-3",
    )
    with pytest.raises(AssertionError, match="no mock"):
        check_expectations(
            fixture,
            [
                AssertionResult(
                    passed=False,
                    name="all_tool_calls_mocked",
                    detail="no mock for recall({'query': 'x'}) at nth=1",
                )
            ],
        )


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
