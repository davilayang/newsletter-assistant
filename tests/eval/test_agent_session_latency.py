"""Unit tests for `eval.merge_gates.agent_session.assertions.latency`."""

from eval.merge_gates.agent_session.assertions.latency import (
    check_total_duration_under_ms,
    check_ttft_p90_under_ms,
)


def test_ttft_p90_under_ms_green_when_all_below_threshold():
    result = check_ttft_p90_under_ms([500.0, 800.0, 1200.0, 900.0], threshold_ms=8000)
    assert result.passed is True


def test_ttft_p90_under_ms_red_when_p90_breaches():
    # 8 fast + 2 slow → linear-interpolation p90 lands at 10_000
    samples = [200.0] * 8 + [10_000.0, 10_000.0]
    result = check_ttft_p90_under_ms(samples, threshold_ms=8000)
    assert result.passed is False
    assert "8000" in result.detail or "p90" in result.detail.lower()


def test_ttft_p90_under_ms_green_when_one_outlier_below_p90():
    # one outlier among 10 samples never lifts p90 past the rest
    samples = [500.0] * 9 + [9_999.0]
    result = check_ttft_p90_under_ms(samples, threshold_ms=8000)
    assert result.passed is True


def test_ttft_p90_under_ms_green_when_no_samples():
    result = check_ttft_p90_under_ms([], threshold_ms=8000)
    assert result.passed is True


def test_ttft_p90_skips_none_values():
    result = check_ttft_p90_under_ms([None, 500.0, 800.0], threshold_ms=8000)
    assert result.passed is True


def test_total_duration_under_ms_green_when_under_threshold():
    result = check_total_duration_under_ms(45_000, threshold_ms=60_000)
    assert result.passed is True


def test_total_duration_under_ms_red_when_over_threshold():
    result = check_total_duration_under_ms(120_000, threshold_ms=60_000)
    assert result.passed is False
    assert "60000" in result.detail or "120000" in result.detail


def test_total_duration_under_ms_green_when_total_unknown():
    result = check_total_duration_under_ms(None, threshold_ms=60_000)
    assert result.passed is True
