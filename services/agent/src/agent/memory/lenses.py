# src/agent/memory/lenses.py
# Lens definitions and loader.

import logging

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

# Resolve project root from this file's location.
# This file lives at: services/agent/src/agent/memory/lenses.py
# Project root is 5 parents up:
#   parents[0] = memory/
#   parents[1] = agent/
#   parents[2] = src/
#   parents[3] = agent/  (the service)
#   parents[4] = services/
#   parents[5] = newsletter-assistant/  (project root)
_CONFIG_PATH = Path(__file__).resolve().parents[5] / "config" / "lenses.yaml"


@dataclass(frozen=True)
class Lens:
    name: str
    instruction: str
    relation_filter: list[str]
    triggers: list[str]
    suppresses_profile: bool


@lru_cache(maxsize=4)
def _read_config(config_path: Path) -> dict:
    """Read and parse lenses.yaml. Cached per config_path."""
    with open(config_path) as f:
        return yaml.safe_load(f)


def load_lenses(config_path: Path = _CONFIG_PATH) -> dict[str, Lens]:
    """Load lens definitions from config/lenses.yaml.

    Returns a dict keyed by lens name. Cached per config_path so per-turn
    callers don't re-parse the YAML file.
    """
    data = _read_config(config_path)

    lenses: dict[str, Lens] = {}
    for name, cfg in data["lenses"].items():
        lenses[name] = Lens(
            name=name,
            instruction=cfg["instruction"].strip(),
            relation_filter=list(cfg["relation_filter"]),
            triggers=list(cfg["triggers"]),
            suppresses_profile=bool(cfg["suppresses_profile"]),
        )
    return lenses


def get_default_lens(config_path: Path = _CONFIG_PATH) -> str:
    """Return the name of the default lens (used when no override or inference fires)."""
    return _read_config(config_path)["default_lens"]
