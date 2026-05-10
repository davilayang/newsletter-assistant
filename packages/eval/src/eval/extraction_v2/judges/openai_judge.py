"""OpenAI judge — gpt-4.1 (stronger than the gpt-4.1-mini extractor for independence)."""

from __future__ import annotations

import json

from openai import AsyncOpenAI

from ..schema import JudgeVerdict
from .base import JUDGE_SYSTEM_PROMPT, build_user_message

JUDGE_ID = "gpt-4.1"
_TEMPERATURE = 0.0
_MAX_TOKENS = 1500


async def judge_pairwise(
    client: AsyncOpenAI,
    *,
    source: str,
    x: str,
    y: str,
) -> JudgeVerdict:
    """Judge a single (X, Y) extraction pair. Caller handles position randomisation."""
    resp = await client.chat.completions.create(
        model=JUDGE_ID,
        temperature=_TEMPERATURE,
        max_completion_tokens=_MAX_TOKENS,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": build_user_message(source, x, y)},
        ],
    )
    raw = resp.choices[0].message.content or "{}"
    parsed = json.loads(raw)
    return JudgeVerdict(judge_id=JUDGE_ID, **parsed)
