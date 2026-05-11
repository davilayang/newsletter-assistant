"""Anthropic judge — claude-sonnet-4-6 (different model family from openai judge)."""

from __future__ import annotations

import re

from anthropic import AsyncAnthropic

from ..schema import JudgeVerdict
from .base import (
    build_user_message,
    parse_failure_verdict,
    parse_judge_response,
)

JUDGE_ID = "claude-sonnet-4-6"
_TEMPERATURE = 0.0
_MAX_TOKENS = 2500  # bumped from 1500 — judge with 5 list fields can exceed 1500

# Greedy match — the lazy `\{.*?\}` previously stopped at the first `}` which
# would silently grab the wrong slice the moment a JudgeVerdict field contained
# a nested object (e.g. future per-dimension rubric scores).
_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


def _strip_code_fences(text: str) -> str:
    """Anthropic occasionally wraps JSON in ```json ... ``` despite instructions."""
    fenced = _FENCED_JSON.search(text)
    return fenced.group(1) if fenced else text


async def judge_pairwise(
    client: AsyncAnthropic,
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
        resp = await client.messages.create(
            model=JUDGE_ID,
            temperature=_TEMPERATURE,
            max_tokens=_MAX_TOKENS,
            system=system_prompt,
            messages=[{"role": "user", "content": build_user_message(source, x, y)}],
        )
    except Exception as e:  # noqa: BLE001 — eval harness should not crash on SDK errors
        return parse_failure_verdict(JUDGE_ID, f"sdk_error: {e!r}")
    raw = "".join(b.text for b in resp.content if b.type == "text")
    return parse_judge_response(JUDGE_ID, _strip_code_fences(raw))
