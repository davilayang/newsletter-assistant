#!/usr/bin/env python3
"""Compare two eval result JSON files (from pytest-json-report).

Usage:
    uv run python scripts/compare_eval.py results/eval_modelA.json results/eval_modelB.json
"""

import json
import sys


def load_results(path: str) -> dict[str, str]:
    """Load JSON report and return {test_name: outcome} map."""
    with open(path) as f:
        data = json.load(f)

    results = {}
    for test in data.get("tests", []):
        # test["nodeid"] is like "tests/agent/test_scenarios.py::test_scenario[name]"
        # Extract just the scenario name
        nodeid = test["nodeid"]
        name = nodeid.split("[", 1)[1].rstrip("]") if "[" in nodeid else nodeid
        results[name] = test["outcome"]  # "passed", "failed", "skipped"
    return results


def extract_model(path: str, data: dict) -> str:
    """Try to extract model name from the file path or environment metadata."""
    # pytest-json-report stores environment info
    env = data.get("environment", {})
    for key, value in env.items():
        if "EVAL_MODEL" in str(key):
            return str(value)
    # Fallback: parse from filename (eval_<model>_<timestamp>.json)
    basename = path.rsplit("/", 1)[-1]
    parts = basename.replace("eval_", "").rsplit("_", 2)
    if len(parts) >= 2:
        return parts[0]
    return basename


def main():
    if len(sys.argv) != 3:
        print("Usage: uv run python scripts/compare_eval.py <file_a.json> <file_b.json>")
        sys.exit(1)

    path_a, path_b = sys.argv[1], sys.argv[2]

    with open(path_a) as f:
        data_a = json.load(f)
    with open(path_b) as f:
        data_b = json.load(f)

    model_a = extract_model(path_a, data_a)
    model_b = extract_model(path_b, data_b)

    results_a = load_results(path_a)
    results_b = load_results(path_b)

    all_tests = sorted(set(results_a.keys()) | set(results_b.keys()))

    # Column widths
    name_w = max(len(t) for t in all_tests) if all_tests else 20
    col_w = max(len(model_a), len(model_b), 8)

    # Header
    print(f"\n{'Scenario':<{name_w}}  {model_a:^{col_w}}  {model_b:^{col_w}}  Delta")
    print(f"{'-' * name_w}  {'-' * col_w}  {'-' * col_w}  -----")

    # Counters
    same = 0
    improved = 0  # failed in A, passed in B
    regressed = 0  # passed in A, failed in B

    for test in all_tests:
        a = results_a.get(test, "missing")
        b = results_b.get(test, "missing")

        # Status symbols
        sa = "PASS" if a == "passed" else "FAIL" if a == "failed" else a.upper()
        sb = "PASS" if b == "passed" else "FAIL" if b == "failed" else b.upper()

        # Delta
        if a == b:
            delta = ""
            same += 1
        elif a == "passed" and b != "passed":
            delta = "<< regressed"
            regressed += 1
        elif a != "passed" and b == "passed":
            delta = ">> improved"
            improved += 1
        else:
            delta = "~~ changed"

        print(f"{test:<{name_w}}  {sa:^{col_w}}  {sb:^{col_w}}  {delta}")

    # Summary
    total = len(all_tests)
    print(f"\n{'-' * (name_w + col_w * 2 + 10)}")
    print(f"Total: {total}  |  Same: {same}  |  Improved: {improved}  |  Regressed: {regressed}")

    passed_a = sum(1 for v in results_a.values() if v == "passed")
    passed_b = sum(1 for v in results_b.values() if v == "passed")
    print(f"Pass rate: {model_a} {passed_a}/{len(results_a)}  |  {model_b} {passed_b}/{len(results_b)}")
    print()


if __name__ == "__main__":
    main()
