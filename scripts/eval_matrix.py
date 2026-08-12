"""Render a per-(prompt-label, probe) matrix from pytest-json-report output.

Built for the MAIN_AGENT_PROMPT_LABELS=v4,v5,... sweep workflow on the
turn_decisions and run_effects harnesses. Test IDs come parametrised as
`test_turn_decisions[prompt=<label>-<probe>[::<variation>]]` (turn_decisions) or
`test_run_effects_fixture[<fixture>]` (run_effects, single-label
per run). The tool groups by (label, probe-with-variation) and prints a
table with regression / fix highlighting against a chosen baseline.

Usage:
    # Single JSON containing multiple labels (preferred — one sweep run)
    uv run python scripts/eval_matrix.py results/sweep.json

    # Multiple per-label JSONs (when sweeps run separately)
    uv run python scripts/eval_matrix.py results/v4.json results/v5.json

    # Pick the baseline explicitly (default: first label alphanumerically)
    uv run python scripts/eval_matrix.py results/sweep.json --baseline v4
"""

import argparse
import json
import re
import sys

from collections import defaultdict
from pathlib import Path

_PARAM_RE = re.compile(r"\[(?P<param>[^\]]+)\]$")
_PROMPT_PREFIX_RE = re.compile(r"^prompt=(?P<rest>.+)$")


def _parse_nodeid(
    nodeid: str, known_labels: list[str] | None = None
) -> tuple[str | None, str]:
    """Return (label, probe_id) from a pytest nodeid.

    - `test_turn_decisions.py::test_turn_decisions[prompt=v4-document_keep::write_this_down]`
      → ('v4', 'document_keep::write_this_down')
    - `test_run_effects.py::test_run_effects_fixture[save_brief_lands_on]`
      → (None, 'save_brief_lands_on')

    When `known_labels` is provided, prefer the longest-matching prefix —
    correct for hyphenated labels like `v5-heavy` or `v4-no-policy` that
    a greedy first-hyphen split would mangle. Otherwise fall back to
    first-hyphen split (works for hyphen-free labels like `v4` / `v5`).
    """
    m = _PARAM_RE.search(nodeid)
    if not m:
        return (None, nodeid)
    param = m.group("param")
    pm = _PROMPT_PREFIX_RE.match(param)
    if not pm:
        return (None, param)
    rest = pm.group("rest")
    if known_labels:
        # Longest-prefix match first — `v5-heavy` beats `v5`.
        for label in sorted(known_labels, key=len, reverse=True):
            if rest == label:
                return (label, "")
            if rest.startswith(f"{label}-"):
                return (label, rest[len(label) + 1 :])
        return (None, rest)
    # Fallback: first-hyphen split. Wrong for hyphenated labels — use
    # --labels to disambiguate when those are in play.
    if "-" in rest:
        label, probe = rest.split("-", 1)
        return (label, probe)
    return (rest, "")


def _load_results(path: Path) -> list[dict]:
    data = json.loads(path.read_text())
    return data.get("tests", [])


def _collect(
    paths: list[Path],
    fallback_label_from_filename: bool,
    known_labels: list[str] | None = None,
) -> tuple[dict[tuple[str, str], str], set[str], set[str]]:
    """Return (cells, labels, probes).

    cells[(label, probe)] = 'pass' | 'fail' | 'skip' | 'error'
    """
    cells: dict[tuple[str, str], str] = {}
    labels: set[str] = set()
    probes: set[str] = set()
    for path in paths:
        for test in _load_results(path):
            nodeid = test.get("nodeid", "")
            outcome = test.get("outcome", "unknown")
            label, probe = _parse_nodeid(nodeid, known_labels)
            if label is None and fallback_label_from_filename:
                label = path.stem
            if label is None:
                label = "(default)"
            cells[(label, probe)] = outcome
            labels.add(label)
            probes.add(probe)
    return cells, labels, probes


_ICON = {"passed": "✓", "failed": "✗", "skipped": "-", "error": "E"}


def _icon(outcome: str | None) -> str:
    return _ICON.get(outcome or "", "?")


def _annotate(
    baseline: str, candidate: str, base: str | None, cand: str | None
) -> str:
    if base is None or cand is None:
        return ""
    if base == cand:
        return ""
    if base == "passed" and cand == "failed":
        return "REGRESSION"
    if base == "failed" and cand == "passed":
        return "FIX"
    return f"{base}→{cand}"


def render(cells: dict, labels: set, probes: set, baseline: str | None) -> str:
    sorted_labels = sorted(labels)
    if baseline is None:
        baseline = sorted_labels[0]
    others = [label for label in sorted_labels if label != baseline]
    cols = [baseline, *others]

    sorted_probes = sorted(probes)
    name_w = max(len(p) for p in sorted_probes) if sorted_probes else 20
    name_w = max(name_w, 6)
    col_w = max(max(len(c) for c in cols), 8)

    lines: list[str] = []
    header = f"{'Probe':<{name_w}}  " + "  ".join(f"{c:>{col_w}}" for c in cols)
    lines.append(header)
    lines.append("-" * len(header))

    regressions: dict[str, int] = defaultdict(int)
    fixes: dict[str, int] = defaultdict(int)
    deltas: list[tuple[str, str, str]] = []

    for probe in sorted_probes:
        cells_row = [
            f"{_icon(cells.get((c, probe))):>{col_w}}" for c in cols
        ]
        notes: list[str] = []
        base_outcome = cells.get((baseline, probe))
        for other in others:
            cand_outcome = cells.get((other, probe))
            ann = _annotate(baseline, other, base_outcome, cand_outcome)
            if ann == "REGRESSION":
                regressions[other] += 1
                notes.append(f"{other}: REGRESSION")
                deltas.append((other, probe, "REGRESSION"))
            elif ann == "FIX":
                fixes[other] += 1
                notes.append(f"{other}: FIX")
                deltas.append((other, probe, "FIX"))
        suffix = "  ← " + " | ".join(notes) if notes else ""
        lines.append(f"{probe:<{name_w}}  " + "  ".join(cells_row) + suffix)

    lines.append("")
    lines.append(f"Baseline: {baseline}")
    for other in others:
        lines.append(
            f"  vs {other}:  +{fixes[other]} fixed, "
            f"{regressions[other]} regressed"
        )

    if deltas:
        lines.append("")
        lines.append("Deltas:")
        for label, probe, kind in deltas:
            lines.append(f"  [{kind:<10}] {label}  {probe}")

    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "results",
        nargs="+",
        type=Path,
        help="One or more pytest-json-report JSONs.",
    )
    ap.add_argument(
        "--baseline",
        default=None,
        help="Label to treat as the baseline (default: first alphanumerically).",
    )
    ap.add_argument(
        "--label-from-filename",
        action="store_true",
        help=(
            "When a nodeid lacks `prompt=<label>-` prefix, use the source "
            "JSON's filename stem as the label (useful for per-label runs)."
        ),
    )
    ap.add_argument(
        "--labels",
        default=None,
        help=(
            "Comma-separated list of known prompt labels (e.g. "
            "`v4,v5,v5-heavy`). Required when any label contains a hyphen "
            "— greedy first-hyphen splitting mangles `v5-heavy`. With this "
            "flag the parser uses longest-prefix matching against the list."
        ),
    )
    args = ap.parse_args()
    known_labels = (
        [label.strip() for label in args.labels.split(",") if label.strip()]
        if args.labels
        else None
    )

    for path in args.results:
        if not path.is_file():
            print(f"eval_matrix: not a file: {path}", file=sys.stderr)
            return 2

    cells, labels, probes = _collect(
        args.results, args.label_from_filename, known_labels
    )
    if not cells:
        print("eval_matrix: no tests found in inputs", file=sys.stderr)
        return 2
    if len(labels) < 2:
        print(
            f"eval_matrix: only one label found ({labels}). "
            f"Pass multiple per-label JSONs or use --label-from-filename.",
            file=sys.stderr,
        )

    print(render(cells, labels, probes, args.baseline))
    return 0


if __name__ == "__main__":
    sys.exit(main())
