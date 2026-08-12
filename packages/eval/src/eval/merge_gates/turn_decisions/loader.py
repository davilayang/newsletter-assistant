"""LLM-probe YAML loader.

Probes are defined as YAML files (one or more probes per file) under
``packages/eval/src/eval/merge_gates/turn_decisions/fixtures/``. Each YAML entry becomes one
parametrised test case; entries with a ``variations`` list expand into N+1
cases (the base turns plus one per variation, replacing the last user
message).
"""

import copy

from pathlib import Path
from typing import Any

import yaml

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def load_probes(fixtures_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Load probes from all YAML files in ``fixtures_dir`` and expand variations.

    A probe with ``variations`` produces N+1 test cases: the original
    ``turns`` plus one per variation (replacing the last user turn's content).
    """
    base = Path(fixtures_dir) if fixtures_dir else _DEFAULT_FIXTURES_DIR

    raw: list[dict[str, Any]] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        raw.extend(yaml.safe_load(yaml_file.read_text()) or [])

    expanded: list[dict[str, Any]] = []

    for probe in raw:
        expanded.append(probe)

        variations = probe.get("variations", [])
        if not variations:
            continue

        for variation in variations:
            variant = copy.deepcopy(probe)
            variant.pop("variations", None)

            for turn in reversed(variant["turns"]):
                if turn["role"] == "user":
                    turn["content"] = variation
                    break

            slug = variation[:40].replace(" ", "_").replace("/", "_")
            variant["name"] = f"{probe['name']}::{slug}"
            expanded.append(variant)

    return expanded


def probe_ids(probes: list[dict[str, Any]]) -> list[str]:
    """Return the list of probe names — used as pytest parametrise IDs."""
    return [s["name"] for s in probes]
