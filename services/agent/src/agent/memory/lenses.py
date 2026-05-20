# src/agent/memory/lenses.py
# Lens definitions and loader.

import logging
import os

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from core.config import settings

if TYPE_CHECKING:
    from knowledge.session_store import FactRow

logger = logging.getLogger(__name__)

_CONFIG_PATH: Path = settings.paths.lenses_yaml


def _lens_enabled() -> bool:
    # Per-call read so flipping MEMORY_LENS_ENABLED in a running container takes
    # effect on the next turn without restart — the deprecation experiment relies
    # on a seconds-scale rollback.
    return os.getenv("MEMORY_LENS_ENABLED", "true").lower() != "false"


@dataclass(frozen=True)
class Lens:
    name: str
    instruction: str
    relation_filter: list[str]
    triggers: list[str]
    suppresses_profile: bool


_DISABLED_LENS = Lens(
    name="disabled",
    instruction="",
    relation_filter=[],
    triggers=[],
    suppresses_profile=False,
)


@lru_cache(maxsize=4)
def _read_config(config_path: Path) -> dict:
    """Read and parse lenses.yaml. Cached per config_path."""
    with open(config_path) as f:
        return yaml.safe_load(f)


def load_lenses(config_path: Path = _CONFIG_PATH) -> dict[str, Lens]:
    """Load lens definitions from config/lenses.yaml.

    Returns a dict keyed by lens name. Cached per config_path so per-turn
    callers don't re-parse the YAML file.

    Validates each lens's `relation_filter` against config/relations.yaml at
    load time — raises ValueError if any lens references an unknown relation
    key. Catches drift between the two YAML files immediately at startup
    rather than producing silent empty-fact-injection turns later.
    """
    from core.relations import valid_keys

    data = _read_config(config_path)
    allowed_relations = valid_keys()

    lenses: dict[str, Lens] = {}
    for name, cfg in data["lenses"].items():
        relation_filter = list(cfg["relation_filter"])
        unknown = [r for r in relation_filter if r not in allowed_relations]
        if unknown:
            raise ValueError(
                f"Lens '{name}' references unknown relation(s) {unknown!r}. "
                f"Valid relations (from config/relations.yaml): "
                f"{sorted(allowed_relations)}"
            )
        lenses[name] = Lens(
            name=name,
            instruction=cfg["instruction"].strip(),
            relation_filter=relation_filter,
            triggers=list(cfg["triggers"]),
            suppresses_profile=bool(cfg["suppresses_profile"]),
        )
    return lenses


def get_default_lens(config_path: Path = _CONFIG_PATH) -> str:
    """Return the name of the default lens (used when no override or inference fires)."""
    return _read_config(config_path)["default_lens"]


def pick_lens(
    user_text: str,
    facts: "list[FactRow]",
    topic: str | None,
    *,
    config_path: Path = _CONFIG_PATH,
) -> tuple[Lens, str]:
    """Pick a lens for this turn.

    Priority order:
      1. Explicit override — first matching trigger phrase in user_text
      2. Inferred from profile match — substring match between topic and fact
         objects (project-relation match → applicability;
         curiosity-only match → explore)
      3. Default — applicability lens (or whatever default_lens resolves to)

    Returns (lens, chosen_by) where chosen_by is 'override' | 'inferred' | 'default'.
    When MEMORY_LENS_ENABLED=false, short-circuits to a passthrough sentinel.
    """
    if not _lens_enabled():
        return _DISABLED_LENS, "disabled"

    lenses_by_name = load_lenses(config_path)
    default_name = get_default_lens(config_path)

    user_text_lower = user_text.lower()

    # 1. Explicit override
    for lens in lenses_by_name.values():
        for trigger in lens.triggers:
            if trigger.lower() in user_text_lower:
                return lens, "override"

    # 2. Inferred from profile match — case-insensitive substring (either direction)
    if topic:
        topic_lower = topic.lower()
        matched_relations: set[str] = set()
        for fact in facts:
            obj_lower = fact.object.lower()
            if obj_lower in topic_lower or topic_lower in obj_lower:
                matched_relations.add(fact.relation)

        if "project" in matched_relations:
            return lenses_by_name["applicability"], "inferred"
        if matched_relations and matched_relations.issubset({"curiosity"}):
            return lenses_by_name["explore"], "inferred"

    # 3. Default
    return lenses_by_name[default_name], "default"
