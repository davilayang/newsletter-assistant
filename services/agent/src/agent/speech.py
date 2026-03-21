# src/agent/speech.py
# TTS text normalisation — loaded from config/speech_replacements.yaml.

import re

from pathlib import Path

import yaml

_SPEECH_REPLACEMENTS_PATH = (
    Path(__file__).parents[4] / "config" / "speech_replacements.yaml"
)


def _load_speech_replacements() -> list[tuple[re.Pattern, str]]:
    """Load TTS normalisation rules from speech_replacements.yaml."""
    with _SPEECH_REPLACEMENTS_PATH.open() as f:
        entries = yaml.safe_load(f)
    return [(re.compile(e["pattern"]), e["replacement"]) for e in entries]


_SPEECH_REPLACEMENTS = _load_speech_replacements()


def normalize_for_speech(text: str) -> str:
    """Apply all speech replacement rules to *text* and return the result."""
    for pattern, replacement in _SPEECH_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text
