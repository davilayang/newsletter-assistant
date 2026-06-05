# src/agent/speech.py
# TTS text normalisation — loaded from config/speech_replacements.yaml.

import re

from collections.abc import AsyncIterable

from core.config_loaders import load_speech_replacements

_SPEECH_REPLACEMENTS: list[tuple[re.Pattern, str]] = [
    (re.compile(e["pattern"]), e["replacement"]) for e in load_speech_replacements()
]

# Trailing holdback window — chars kept buffered so regex rules that need both
# sides of a token (`\bOpenAI\b`, `(\d+)\.(\d+)%`) survive LLM chunk boundaries.
# Sized for the longest such rule with margin.
_HOLDBACK_CHARS = 32

# Latency cap — if no whitespace appears for this long, flush the buffer as-is
# rather than stall TTS waiting for a safe split.
_MAX_BUFFER_CHARS = 256


def normalize_for_speech(text: str) -> str:
    """Apply all speech replacement rules to *text* and return the result."""
    for pattern, replacement in _SPEECH_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text


async def buffered_normalize_stream(text: AsyncIterable[str]) -> AsyncIterable[str]:
    """Buffer streaming chunks so cross-chunk rules can match.

    LLM token boundaries split sequences like ``OpenAI`` (→ ``Open`` + ``AI``)
    and ``98.3%`` (→ ``98`` + ``.3`` + ``%``) mid-rule. Applying
    ``normalize_for_speech`` per chunk silently drops those substitutions.

    Strategy: hold the trailing window unflushed until either more chunks
    arrive or the stream ends. Flush head text at the last whitespace inside
    the safe zone so we never split a word mid-rule. Force-flush past the
    latency cap to avoid stalling TTS on punctuation-less runs.
    """
    buffer = ""
    async for chunk in text:
        buffer += chunk
        if len(buffer) > _HOLDBACK_CHARS:
            safe_end = len(buffer) - _HOLDBACK_CHARS
            split = buffer.rfind(" ", 0, safe_end)
            if split != -1:
                head, buffer = buffer[: split + 1], buffer[split + 1 :]
                yield normalize_for_speech(head)
            elif len(buffer) > _MAX_BUFFER_CHARS:
                yield normalize_for_speech(buffer)
                buffer = ""
    if buffer:
        yield normalize_for_speech(buffer)
