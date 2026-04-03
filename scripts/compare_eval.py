#!/usr/bin/env python3
"""Compare eval result JSON files (from pytest-json-report) across N models.

Usage:
    uv run python scripts/compare_eval.py \
        results/model_a.json results/model_b.json [results/model_c.json ...]
    uv run python scripts/compare_eval.py results/*
"""

import json
import sys

# ANSI color codes
GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"


def load_results(path: str) -> dict[str, str]:
    """Load JSON report and return {test_name: outcome} map."""
    with open(path) as f:
        data = json.load(f)

    results = {}
    for test in data.get("tests", []):
        nodeid = test["nodeid"]
        name = nodeid.split("[", 1)[1].rstrip("]") if "[" in nodeid else nodeid
        results[name] = test["outcome"]
    return results


def extract_model(path: str) -> str:
    """Extract model name from filename (eval_<model>_<timestamp>.json)."""
    with open(path) as f:
        data = json.load(f)
    env = data.get("environment", {})
    for key, value in env.items():
        if "EVAL_MODEL" in str(key):
            return str(value)
    basename = path.rsplit("/", 1)[-1]
    parts = basename.replace("eval_", "").rsplit("_", 2)
    if len(parts) >= 2:
        return parts[0]
    return basename


def colorize_status(outcome: str) -> str:
    """Color a status string: green=PASS, red=FAIL, yellow=other."""
    if outcome == "passed":
        return f"{GREEN}PASS{RESET}"
    elif outcome == "failed":
        return f"{RED}FAIL{RESET}"
    elif outcome == "missing":
        return f"{DIM}  - {RESET}"
    else:
        return f"{YELLOW}{outcome.upper()}{RESET}"


def plain_status(outcome: str) -> str:
    """Plain status for width calculation (no ANSI codes)."""
    if outcome == "passed":
        return "PASS"
    elif outcome == "failed":
        return "FAIL"
    elif outcome == "missing":
        return "  - "
    else:
        return outcome.upper()


def main():
    if len(sys.argv) < 3:
        print(
            "Usage: uv run python scripts/compare_eval.py "
            "<file1.json> <file2.json> [file3.json ...]"
        )
        sys.exit(1)

    paths = sys.argv[1:]

    # Load all models
    models = []
    all_results = []
    for path in paths:
        model = extract_model(path)
        results = load_results(path)
        models.append(model)
        all_results.append(results)

    # Collect all test names
    all_tests = sorted(
        set().union(*(r.keys() for r in all_results))
    )

    # Column widths
    name_w = max((len(t) for t in all_tests), default=20)
    col_w = max(max((len(m) for m in models), default=8), 6)

    # Header
    header_cols = "  ".join(f"{m:^{col_w}}" for m in models)
    print(f"\n{BOLD}{'Scenario':<{name_w}}  {header_cols}{RESET}")
    sep_cols = "  ".join("-" * col_w for _ in models)
    print(f"{'-' * name_w}  {sep_cols}")

    # Rows
    regression_count = 0
    for test in all_tests:
        outcomes = [r.get(test, "missing") for r in all_results]

        # Color each status, center within column
        colored_cols = []
        for outcome in outcomes:
            plain = plain_status(outcome)
            colored = colorize_status(outcome)
            # Pad with spaces to match col_w (accounting for ANSI codes)
            pad = col_w - len(plain)
            left = pad // 2
            right = pad - left
            colored_cols.append(f"{' ' * left}{colored}{' ' * right}")

        row = "  ".join(colored_cols)

        # Delta: check if any model differs from the first
        has_diff = len(set(outcomes)) > 1
        if has_diff:
            # Check if it's a regression (first model passed, any later failed)
            if outcomes[0] == "passed" and any(o == "failed" for o in outcomes[1:]):
                delta = f"{RED}<< regressed{RESET}"
                regression_count += 1
            elif outcomes[0] == "failed" and any(o == "passed" for o in outcomes[1:]):
                delta = f"{GREEN}>> improved{RESET}"
            else:
                delta = f"{YELLOW}~~ differs{RESET}"
        else:
            delta = ""

        test_label = f"{BOLD}{YELLOW}{test}{RESET}" if has_diff else test
        # ANSI codes don't count for padding, so pad manually when highlighted
        if has_diff:
            test_label += " " * (name_w - len(test))
        else:
            test_label = f"{test:<{name_w}}"
        print(f"{test_label}  {row}  {delta}")

    # Summary
    print(f"\n{'-' * (name_w + (col_w + 2) * len(models) + 10)}")

    pass_rates = []
    for i, model in enumerate(models):
        passed = sum(1 for v in all_results[i].values() if v == "passed")
        total = len(all_results[i])
        pass_rates.append(f"{model} {GREEN}{passed}{RESET}/{total}")

    print(f"{BOLD}Pass rate:{RESET}  {'  |  '.join(pass_rates)}")

    # Count differences
    diffs = sum(
        1 for t in all_tests if len(set(r.get(t, "missing") for r in all_results)) > 1
    )
    same = len(all_tests) - diffs
    print(
        f"Total: {len(all_tests)}  |  "
        f"Same: {same}  |  "
        f"Differences: {YELLOW}{diffs}{RESET}  |  "
        f"Regressions: {RED}{regression_count}{RESET}"
    )
    print()


if __name__ == "__main__":
    main()
