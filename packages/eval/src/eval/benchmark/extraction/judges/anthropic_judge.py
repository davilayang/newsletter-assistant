"""Anthropic judge — claude-sonnet-4-6 (different model family from openai judge)."""

from __future__ import annotations

import json
import re

from anthropic import AsyncAnthropic

from ..schema import JudgeVerdict
from .base import JUDGE_SYSTEM_PROMPT, build_user_message

JUDGE_ID = "claude-sonnet-4-6"
_TEMPERATURE = 0.0
_MAX_TOKENS = 1500


def _extract_json(text: str) -> dict:
    # Anthropic models occasionally wrap JSON in ```json ... ``` despite instructions.
    # Strip code fences before parsing.
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    return json.loads(text)


async def judge_pairwise(
    client: AsyncAnthropic,
    *,
    source: str,
    x: str,
    y: str,
) -> JudgeVerdict:
    resp = await client.messages.create(
        model=JUDGE_ID,
        temperature=_TEMPERATURE,
        max_tokens=_MAX_TOKENS,
        system=JUDGE_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": build_user_message(source, x, y)}],
    )
    raw = "".join(b.text for b in resp.content if b.type == "text")
    parsed = _extract_json(raw)
    return JudgeVerdict(judge_id=JUDGE_ID, **parsed)
