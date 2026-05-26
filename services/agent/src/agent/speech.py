# src/agent/speech.py
# TTS text normalisation — loaded from config/speech_replacements.yaml.

import re

from core.config_loaders import load_speech_replacements

_SPEECH_REPLACEMENTS: list[tuple[re.Pattern, str]] = [
    (re.compile(e["pattern"]), e["replacement"]) for e in load_speech_replacements()
]


def normalize_for_speech(text: str) -> str:
    """Apply all speech replacement rules to *text* and return the result."""
    for pattern, replacement in _SPEECH_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text
