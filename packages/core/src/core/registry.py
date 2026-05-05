# core/registry.py
# Cached loaders for YAML config files used across the project.
#
# Why this exists:
#   Several modules (agent.subscriptions.registry, frontend.page,
#   knowledge.fetcher.orchestrator) used to each open subscriptions.yaml and
#   call yaml.safe_load independently. That meant the same file was parsed 3+
#   times per process and any schema change had to be threaded through every
#   caller. Single-caller YAMLs (models.yaml, speech_replacements.yaml,
#   quick_replies.yaml) also funneled through this module so error handling
#   and caching are uniform.
#
# Not included here (each owns specific typed parsing already):
#   - relations.yaml      → core.relations.load_relations
#   - lenses.yaml         → agent.memory.lenses.load_lenses
#   - help.yaml           → agent.help.load_help
#   - themes/<name>.yaml  → frontend.theme.Theme
#
# Loaders are @functools.cache'd — first call reads from disk, subsequent
# calls return the same parsed object. Tests can call <loader>.cache_clear()
# to force a re-read.

import functools

from pathlib import Path
from typing import Any

import yaml

from core.config import settings


def _load_yaml(path: Path) -> Any:
    """Open and parse a YAML file. Raises FileNotFoundError or YAMLError on bad input."""
    with path.open() as f:
        return yaml.safe_load(f)


@functools.cache
def load_subscriptions() -> dict[str, dict]:
    """Return the subscriptions registry — single source of truth for
    config/subscriptions.yaml. Used by agent dispatch, frontend chip rendering,
    and knowledge.fetcher Medium-domain lookups."""
    return _load_yaml(settings.paths.subscriptions_yaml)


@functools.cache
def load_models() -> dict:
    """Return the parsed config/models.yaml."""
    return _load_yaml(settings.paths.models_yaml)


@functools.cache
def load_speech_replacements() -> list[dict]:
    """Return the parsed config/speech_replacements.yaml as a list of rules."""
    return _load_yaml(settings.paths.speech_replacements_yaml)


@functools.cache
def load_quick_replies() -> dict:
    """Return the parsed config/quick_replies.yaml."""
    return _load_yaml(settings.paths.quick_replies_yaml)
