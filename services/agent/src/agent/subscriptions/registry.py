# agent/subscriptions/registry.py
# Loads the subscription registry from config/subscriptions.yaml and exposes
# resolution helpers used by both the email and podcast source modules.

import yaml

from core.config import settings

_SUBSCRIPTIONS_PATH = settings.paths.subscriptions_yaml


# TODO: This should be deduplicated, multiple functions doing the same thing
def _load_subscriptions() -> dict[str, dict]:
    """Load subscription registry from subscriptions.yaml."""
    with _SUBSCRIPTIONS_PATH.open() as f:
        return yaml.safe_load(f)


SUBSCRIPTIONS: dict[str, dict] = _load_subscriptions()


def _build_subscription_names() -> str:
    """Build a speech-alias mapping table for the LLM system prompt."""
    lines: list[str] = []
    for key, cfg in SUBSCRIPTIONS.items():
        aliases = cfg.get("speech_aliases", [cfg["label"]])
        aliases_str = " / ".join(f'"{a}"' for a in aliases)
        lines.append(f"  {aliases_str} → {key}")
    return "\n".join(lines)


SUBSCRIPTION_NAMES = _build_subscription_names()


def resolve(name: str) -> tuple[str, dict] | None:
    """Return (canonical_key, config) for a given name, using fuzzy matching."""
    key = name.lower().strip()
    # TODO: Remove fuzzy matching, tool will handle the incorrect keys
    # and prompt LLM to use the right ones
    if key in SUBSCRIPTIONS.keys():
        return key, SUBSCRIPTIONS[key]
    for canonical, cfg in SUBSCRIPTIONS.items():
        if key in canonical or canonical in key:
            return canonical, cfg
    return None
