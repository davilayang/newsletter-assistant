"""OpenAI judge — gpt-4.1 (stronger than the gpt-4.1-mini extractor for independence)."""

from __future__ import annotations

from openai import AsyncOpenAI

from ..schema import JudgeVerdict
from .base import (
    build_user_message,
    parse_failure_verdict,
    parse_judge_response,
)


def _declared(role: str, fallback: str) -> str:
    """The judge declared for `role`, falling back to `fallback` ONLY when no
    declaration exists.

    An A/B run is a decision race, not a merge gate, so a missing declaration
    should not make the module unimportable — the literal is the historical
    judge. But every other error propagates: a malformed config, and above all
    an independence violation, must not be silently converted into a run that
    looks normal. Swallowing those would defeat the guard this registry exists
    for.
    """
    from core.judges import resolve_judge

    try:
        return resolve_judge(role).model
    except ValueError as exc:
        if "no judge declared" in str(exc):
            return fallback
        raise


JUDGE_ID = _declared("ab_tests.primary", "gpt-4.1")
_TEMPERATURE = 0.0
_MAX_TOKENS = 2500  # bumped from 1500 — judge with 5 list fields can exceed 1500


async def judge_pairwise(
    client: AsyncOpenAI,
    *,
    source: str,
    x: str,
    y: str,
    system_prompt: str,
    content_id: str,
) -> JudgeVerdict:
    """Judge a single (X, Y) extraction pair. Caller handles position randomisation
    and picks which judge prompt version to pass via `system_prompt`.

    `content_id` routes the OpenAI `prompt_cache_key` so re-runs over the same
    content within the 5-min server-side TTL hit the input-token cache.

    Never raises — SDK errors and parse failures both degrade to a tie verdict
    with the error captured in `reasons_for_winner` for audit trail.
    """
    try:
        # Docs: https://developers.openai.com/api/docs/guides/prompt-caching
        resp = await client.chat.completions.create(
            model=JUDGE_ID,
            temperature=_TEMPERATURE,
            max_completion_tokens=_MAX_TOKENS,
            response_format={"type": "json_object"},
            prompt_cache_key=f"bench::judge::{JUDGE_ID}::{content_id}",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": build_user_message(source, x, y)},
            ],
        )
    except Exception as e:  # noqa: BLE001 — eval harness should not crash on SDK errors
        return parse_failure_verdict(JUDGE_ID, f"sdk_error: {e!r}")
    raw = resp.choices[0].message.content or "{}"
    cached = (
        getattr(getattr(resp.usage, "prompt_tokens_details", None), "cached_tokens", 0)
        or 0
        if resp.usage
        else 0
    )
    verdict = parse_judge_response(JUDGE_ID, raw)
    return verdict.model_copy(update={"cached_tokens": cached})
