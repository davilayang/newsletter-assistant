# src/agent/stop.py
# Stop-bypass — short user turns like "stop" / "pause" skip the LLM
# and just halt + acknowledge. Mirrors help.py shape.
#
# Codex critique 2026-05-29: control events (stop / pause / repeat) belong
# as deterministic intercepts BEFORE the LLM, not as intent-classifier
# categories. The classifier was forcing "stop" into `mechanism` →
# policy router → LLM responded to "stop" by restating the locked
# thesis (reproduced in production session newsletter-16483caad3f8
# turn 6432, 2026-05-28, and again in replay 2026-05-29).
#
# Trigger discipline: WHITELIST ONLY (exact match after normalisation),
# ≤3-word cap. Substring match REJECTED — kills false positives like
# "I want to stop using this feature" or "what should I stop doing now".

import logging

from functools import lru_cache
from pathlib import Path

import yaml

from core.config import settings

logger = logging.getLogger(__name__)

_CONFIG_PATH: Path = settings.paths.stop_yaml

_MAX_WORDS = 3


@lru_cache(maxsize=1)
def load_stop(config_path: Path = _CONFIG_PATH) -> tuple[str, tuple[str, ...]]:
    """Load the stop ack message + trigger whitelist. Cached for process lifetime."""
    with open(config_path) as f:
        data = yaml.safe_load(f)
    return data["ack_message"].strip(), tuple(data["triggers"])


def is_stop_request(user_text: str) -> bool:
    """True iff `user_text` matches a stop-shaped phrase.

    Normalisation: lowercase, strip whitespace, strip trailing `.,!?`.
    Match rule: normalised text is IN the whitelist AND length ≤ 3 words.
    Substring match is NOT used — substring would false-positive on
    "I want to stop using this feature" and similar conversational turns
    that contain "stop" without commanding the agent to halt.
    """
    if not user_text:
        return False
    normalised = user_text.lower().strip().rstrip(".,!?")
    if not normalised:
        return False
    if len(normalised.split()) > _MAX_WORDS:
        return False
    _, triggers = load_stop()
    return normalised in triggers
