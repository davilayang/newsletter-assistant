# src/agent/help.py
# /help bypass — pre-rendered help message, lives outside the LLM.
# See spec §6.11.

import logging

from functools import lru_cache
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

# Resolve project root from this file's location.
# This file lives at: services/agent/src/agent/help.py
# Project root is 4 parents up:
#   parents[0] = agent/
#   parents[1] = src/
#   parents[2] = agent/  (the service)
#   parents[3] = services/
#   parents[4] = newsletter-assistant/  (project root)
_CONFIG_PATH = Path(__file__).resolve().parents[4] / "config" / "help.yaml"


@lru_cache(maxsize=1)
def load_help(config_path: Path = _CONFIG_PATH) -> tuple[str, tuple[str, ...]]:
    """Load the help message and trigger phrases. Cached for the process lifetime."""
    with open(config_path) as f:
        data = yaml.safe_load(f)
    return data["help_message"].strip(), tuple(data["triggers"])


def is_help_request(user_text: str) -> bool:
    """Return True if user_text matches any /help trigger phrase (case-insensitive)."""
    if not user_text:
        return False
    text_lower = user_text.lower().strip()
    _, triggers = load_help()
    return any(trigger.lower() in text_lower for trigger in triggers)
