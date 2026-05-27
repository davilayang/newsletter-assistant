# src/core/relations.py
# Single source of truth for the facts-table relation taxonomy.
# See config/relations.yaml for the data; this module is just the loader.

import functools
import logging

from dataclasses import dataclass

import yaml

from core.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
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


@functools.cache
def load_relations() -> tuple[Relation, ...]:
    """Return all defined relations in declared order.

    The order in `config/relations.yaml` is the canonical display order
    used by the drawer. Cached; call `load_relations.cache_clear()` in
    tests to force a re-read.
    """
    path = settings.paths.relations_yaml
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or "relations" not in data:
        raise ValueError(
            f"relations.yaml at {path} is empty or missing top-level 'relations' key"
        )
    relations: list[Relation] = []
    for idx, r in enumerate(data["relations"]):
        if not isinstance(r, dict):
            raise ValueError(
                f"relations.yaml at {path}: entry {idx} must be a mapping, "
                f"got {type(r).__name__}"
            )
        try:
            relations.append(
                Relation(
                    key=r["key"],
                    label=r["label"],
                    description=r["description"],
                    examples=tuple(r.get("examples", ())),
                )
            )
        except KeyError as exc:
            raise ValueError(
                f"relations.yaml at {path}: entry {idx} missing required field {exc}"
            ) from exc
    return tuple(relations)


@functools.cache
def valid_keys() -> frozenset[str]:
    """The set of valid relation keys for input validation."""
    return frozenset(r.key for r in load_relations())
