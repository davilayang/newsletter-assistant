# agent/subscriptions/registry.py
# Voice-agent-side helpers built on top of core.config_loaders.load_subscriptions().
# Exposes the YAML snapshot plus a speech-alias mapping for the LLM prompt.
# Tools index `SUBSCRIPTIONS[source]` directly; the `source` argument is
# Literal-constrained at the tool boundary so unknown keys never reach here.

from core.config_loaders import load_subscriptions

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
