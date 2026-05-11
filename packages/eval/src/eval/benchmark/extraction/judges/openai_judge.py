"""OpenAI judge — gpt-4.1 (stronger than the gpt-4.1-mini extractor for independence)."""

from __future__ import annotations

from openai import AsyncOpenAI

from ..schema import JudgeVerdict
from .base import (
    build_user_message,
    parse_failure_verdict,
    parse_judge_response,
)

JUDGE_ID = "gpt-4.1"
_TEMPERATURE = 0.0
_MAX_TOKENS = 2500  # bumped from 1500 — judge with 5 list fields can exceed 1500


async def judge_pairwise(
    client: AsyncOpenAI,
    *,
    source: str,
    x: str,
    y: str,
    system_prompt: str,
) -> JudgeVerdict:
    """Judge a single (X, Y) extraction pair. Caller handles position randomisation
    and picks which judge prompt version to pass via `system_prompt`.

    Never raises — SDK errors and parse failures both degrade to a tie verdict
    with the error captured in `reasons_for_winner` for audit trail.
    """
    try:
        resp = await client.chat.completions.create(
            model=JUDGE_ID,
            temperature=_TEMPERATURE,
            max_completion_tokens=_MAX_TOKENS,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": build_user_message(source, x, y)},
            ],
        )
    except Exception as e:  # noqa: BLE001 — eval harness should not crash on SDK errors
        return parse_failure_verdict(JUDGE_ID, f"sdk_error: {e!r}")
    raw = resp.choices[0].message.content or "{}"
    return parse_judge_response(JUDGE_ID, raw)
