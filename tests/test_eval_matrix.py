"""Round-trip tests for scripts/eval_matrix.py — parsing nodeids and
rendering the per-(label, probe) matrix with regression / fix detection."""

import json
import subprocess

from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "eval_matrix.py"


def _write_report(path: Path, tests: list[dict]) -> None:
    path.write_text(json.dumps({"tests": tests}))


def _run(report: Path, *extra: str) -> str:
    result = subprocess.run(
        ["uv", "run", "python", str(_SCRIPT), str(report), *extra],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_renders_pass_fail_grid_with_regression_and_fix(tmp_path: Path) -> None:
    """v4 passes A, fails B; v5 passes both — matrix shows REGRESSION/FIX."""
    report = tmp_path / "sweep.json"
    _write_report(
        report,
        [
            {
                "nodeid": "tests/agent/test_turn_decisions.py::test_turn_decisions[prompt=v4-probe_a]",
                "outcome": "passed",
            },
            {
                "nodeid": "tests/agent/test_turn_decisions.py::test_turn_decisions[prompt=v4-probe_b]",
                "outcome": "failed",
            },
            {
                "nodeid": "tests/agent/test_turn_decisions.py::test_turn_decisions[prompt=v5-probe_a]",
                "outcome": "passed",
            },
            {
                "nodeid": "tests/agent/test_turn_decisions.py::test_turn_decisions[prompt=v5-probe_b]",
                "outcome": "passed",
            },
        ],
    )

    out = _run(report, "--baseline", "v4")

    assert "probe_a" in out
    assert "probe_b" in out
    assert "v5: FIX" in out
    assert "+1 fixed, 0 regressed" in out


def test_detects_regression_when_candidate_fails_baseline_pass(tmp_path: Path) -> None:
    report = tmp_path / "sweep.json"
    _write_report(
        report,
        [
            {
                "nodeid": "x::test_turn_decisions[prompt=v4-probe_c]",
                "outcome": "passed",
            },
            {
                "nodeid": "x::test_turn_decisions[prompt=v5-probe_c]",
                "outcome": "failed",
            },
        ],
    )

    out = _run(report, "--baseline", "v4")

    assert "REGRESSION" in out
    assert "+0 fixed, 1 regressed" in out


def test_hyphenated_labels_with_known_list(tmp_path: Path) -> None:
    """`v5-heavy` and `v5` coexist — longest-prefix match avoids mangling."""
    report = tmp_path / "sweep.json"
    _write_report(
        report,
        [
            {
                "nodeid": "x::test_turn_decisions[prompt=v5-probe_a]",
                "outcome": "passed",
            },
            {
                "nodeid": "x::test_turn_decisions[prompt=v5-heavy-probe_a]",
                "outcome": "failed",
            },
        ],
    )

    out = _run(report, "--labels", "v4,v5,v5-heavy", "--baseline", "v5")

    assert "v5-heavy" in out
    # If hyphenated parsing was wrong, `heavy-probe_a` would appear as a probe id.
    assert "heavy-probe_a" not in out
    assert "probe_a" in out
    assert "+0 fixed, 1 regressed" in out


def test_handles_variation_suffix_in_probe_id(tmp_path: Path) -> None:
    """probe::variation IDs are preserved as separate rows."""
    report = tmp_path / "sweep.json"
    _write_report(
        report,
        [
            {
                "nodeid": "x::test_turn_decisions[prompt=v4-doc_keep::write_this_down]",
                "outcome": "passed",
            },
            {
                "nodeid": "x::test_turn_decisions[prompt=v5-doc_keep::write_this_down]",
                "outcome": "passed",
            },
        ],
    )

    out = _run(report)

    assert "doc_keep::write_this_down" in out
