"""Scenario YAML loader.

Scenarios are defined as YAML files (one or more scenarios per file) under
``packages/eval/scenarios/``. Each YAML entry becomes one parametrised test
case; entries with a ``variations`` list expand into N+1 cases (the base
turns plus one per variation, replacing the last user message).
"""

from __future__ import annotations

import copy

from pathlib import Path
from typing import Any

import yaml

# Default fixture directory — packages/eval/scenarios/ (sibling of src/).
# Override via the ``scenarios_dir`` argument to load_scenarios().
_DEFAULT_SCENARIOS_DIR = Path(__file__).resolve().parents[3] / "scenarios"


def load_scenarios(scenarios_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Load scenarios from all YAML files in ``scenarios_dir`` and expand variations.

    A scenario with ``variations`` produces N+1 test cases: the original
    ``turns`` plus one per variation (replacing the last user turn's content).
    """
    base = Path(scenarios_dir) if scenarios_dir else _DEFAULT_SCENARIOS_DIR

    raw: list[dict[str, Any]] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        raw.extend(yaml.safe_load(yaml_file.read_text()) or [])

    expanded: list[dict[str, Any]] = []

    for scenario in raw:
        # Always include the base scenario
        expanded.append(scenario)

        variations = scenario.get("variations", [])
        if not variations:
            continue

        for variation in variations:
            variant = copy.deepcopy(scenario)
            variant.pop("variations", None)

            # Find and replace the last user turn
            for turn in reversed(variant["turns"]):
                if turn["role"] == "user":
                    turn["content"] = variation
                    break

            # Create a short slug from the variation for the test ID
            slug = variation[:40].replace(" ", "_").replace("/", "_")
            variant["name"] = f"{scenario['name']}::{slug}"
            expanded.append(variant)

    return expanded


def scenario_ids(scenarios: list[dict[str, Any]]) -> list[str]:
    """Return the list of scenario names — used as pytest parametrise IDs."""
    return [s["name"] for s in scenarios]
