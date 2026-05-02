# src/core/relations.py
# Single source of truth for the facts-table relation taxonomy.
# See config/relations.yaml for the data; this module is just the loader.

import logging

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

# Resolve project root from this file's location.
# This file: packages/core/src/core/relations.py
#   parents[0] = core/
#   parents[1] = src/
#   parents[2] = core/    (the package)
#   parents[3] = packages/
#   parents[4] = newsletter-assistant/  (project root)
_CONFIG_PATH = Path(__file__).resolve().parents[4] / "config" / "relations.yaml"


@dataclass(frozen=True)
class Relation:
    """One row from `config/relations.yaml` — a profile fact category."""

    key: str
    """Internal identifier; matches the `relation` column in the facts table."""

    label: str
    """User-facing display label (e.g. 'My role', 'Current projects')."""

    description: str
    """One-sentence semantic description; surfaced in tool docstrings + help."""

    examples: tuple[str, ...]
    """Concrete object-text examples; useful for prompts + UI placeholder text."""


@lru_cache(maxsize=4)
def _read_config(config_path: Path) -> dict:
    """Read and parse relations.yaml. Cached per config_path."""
    with open(config_path) as f:
        return yaml.safe_load(f)


def load_relations(config_path: Path = _CONFIG_PATH) -> tuple[Relation, ...]:
    """Return all defined relations in declared order.

    The order in `config/relations.yaml` is the canonical display order
    used by the drawer. Cached via `_read_config`'s lru_cache.
    """
    data = _read_config(config_path)
    return tuple(
        Relation(
            key=r["key"],
            label=r["label"],
            description=r["description"],
            examples=tuple(r.get("examples", ())),
        )
        for r in data["relations"]
    )


def valid_keys(config_path: Path = _CONFIG_PATH) -> frozenset[str]:
    """The set of valid relation keys for input validation."""
    return frozenset(r.key for r in load_relations(config_path))


def label_for(key: str, config_path: Path = _CONFIG_PATH) -> str:
    """Lookup the display label for a relation key. Raises KeyError if unknown."""
    for r in load_relations(config_path):
        if r.key == key:
            return r.label
    raise KeyError(
        f"Unknown relation key {key!r}. Valid: {sorted(valid_keys(config_path))}"
    )
