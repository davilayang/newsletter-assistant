"""LLM-probe YAML loader.

Probes are defined as YAML files (one or more probes per file) under
``packages/eval/src/eval/merge_gates/turn_decisions/fixtures/``. Each YAML entry becomes one
parametrised test case; entries with a ``variations`` list expand into N+1
cases (the base turns plus one per variation, replacing the last user
message).
"""

import copy
import difflib

from pathlib import Path
from typing import Any

import yaml

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


PROBE_KEYS = frozenset(
    {
        "name",
        "dimension",
        "description",
        "turns",
        "variations",
        "quarantine",
        "expected_tools",
        "exact_match",
        "forbidden_tools",
        "expected_tool_arguments",
        "response_must_contain_any",
        "response_must_not_contain",
        "response_llm_judge",
        "samples",
        "pass_threshold",
        "tier",
    }
)
"""Every key a probe may declare — the ones `runner.py` reads by name, plus
`dimension` and `description`, which are documentation for the reader.

Keep in step with the `probe.get(...)` calls in `runner.py`. The runner reads
each key by name and falls back to a default when it is absent, so a
misspelled key asserts nothing while reading as though it does, and the probe
still reports green. `run_effects/loader.py` has rejected unknown fixture keys
since it was written; the two loaders now agree, and that difference between
them was itself the trap — an author who had seen one loader validate
reasonably assumed the other did too."""


def probe_tier(probe: dict[str, Any]) -> str:
    """``gate`` (default) or ``observe``.

    Two things decide where a check belongs: what its failure costs, and
    whether the check itself is trustworthy. ``gate`` is for a failure that is
    silent and harmful, asserted deterministically — tool identity, argument
    values, an exact forbidden string. ``observe`` is for a check that is worth
    watching but must not block a merge, either because it reads a stochastic
    behaviour or because it leans on an LLM judge whose verdict is not stable
    enough to attribute a red to a change.

    Defaulting to ``gate`` keeps every probe that predates this key behaving
    exactly as it did.
    """
    tier = probe.get("tier", "gate")
    if tier not in ("gate", "observe"):
        raise ValueError(
            f"probe {probe.get('name')!r}: tier must be 'gate' or 'observe', "
            f"got {tier!r}"
        )
    return str(tier)


def _reject_unknown_keys(probe: dict[str, Any], source: Path) -> None:
    unknown = set(probe) - PROBE_KEYS
    if not unknown:
        return
    hints = []
    for key in sorted(unknown):
        near = difflib.get_close_matches(key, PROBE_KEYS, n=1)
        hints.append(f"{key!r}" + (f" (did you mean {near[0]!r}?)" if near else ""))
    raise ValueError(
        f"{source.name}: probe {probe.get('name')!r} declares unknown key(s) "
        f"{', '.join(hints)}. Nothing reads them, so the constraint you meant to "
        f"write is not applied and the probe still reports green. "
        f"Known: {sorted(PROBE_KEYS)}."
    )


def load_probes(fixtures_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Load probes from all YAML files in ``fixtures_dir`` and expand variations.

    A probe with ``variations`` produces N+1 test cases: the original
    ``turns`` plus one per variation (replacing the last user turn's content).
    """
    base = Path(fixtures_dir) if fixtures_dir else _DEFAULT_FIXTURES_DIR

    raw: list[dict[str, Any]] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        loaded = yaml.safe_load(yaml_file.read_text()) or []
        for probe in loaded:
            _reject_unknown_keys(probe, yaml_file)
            # Value check here, not in the runner: the runner skips a
            # quarantined probe before it reads the tier, so validating there
            # would let a quarantined probe carry a broken tier until the day
            # someone un-quarantines it.
            probe_tier(probe)
        raw.extend(loaded)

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
