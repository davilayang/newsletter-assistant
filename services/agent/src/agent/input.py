# src/agent/input.py
# Post-STT input normalisation — loaded from config/stt_rewrites.yaml.
#
# Symmetric to ``speech.normalize_for_speech`` (which fixes TTS output);
# this fixes STT garbles before user_text reaches the LLM, /help bypass,
# and /stop bypass. Voice path mutates the LiveKit ChatMessage; text path
# substitutes the event's text inline.

import re

from core.config_loaders import load_stt_rewrites

_STT_REWRITES: list[tuple[re.Pattern, str]] = [
    (re.compile(e["pattern"]), e["replacement"]) for e in load_stt_rewrites()
]


def normalize_stt_input(text: str) -> str:
    """Apply all STT rewrite rules to *text* and return the result."""
    if not text:
        return text
    for pattern, replacement in _STT_REWRITES:
        text = pattern.sub(replacement, text)
    return text
