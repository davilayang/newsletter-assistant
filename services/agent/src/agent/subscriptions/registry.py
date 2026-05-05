# agent/subscriptions/registry.py
# Voice-agent-side helpers built on top of core.registry.load_subscriptions().
# The YAML is loaded once via core; this module exposes the speech-alias
# mapping and the fuzzy resolve() used by the agent tools layer.

from core.registry import load_subscriptions

# Module-level snapshot bound at import time. `load_subscriptions.cache_clear()`
# invalidates the registry cache but does NOT refresh this name — tests that
# swap the YAML must monkeypatch this constant directly (or `agent.subscriptions.SUBSCRIPTIONS`).
SUBSCRIPTIONS: dict[str, dict] = load_subscriptions()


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
