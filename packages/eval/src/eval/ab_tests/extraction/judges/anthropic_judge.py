"""Anthropic judge — claude-sonnet-4-6 (different model family from openai judge)."""

from __future__ import annotations

import re

from anthropic import AsyncAnthropic
from anthropic.types import TextBlockParam

from ..schema import JudgeVerdict
from .base import (
    length_normalize,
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


JUDGE_ID = _declared("ab_tests.secondary", "claude-sonnet-4-6")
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
    content_id: str,
) -> JudgeVerdict:
    """Judge a single (X, Y) extraction pair. Caller handles position randomisation
    and picks which judge prompt version to pass via `system_prompt`.

    The user message is split into two content blocks so the SOURCE block (stable
    across the swapped pair and across A/B prompt labels for the same content) can
    be marked `cache_control: ephemeral`. Anthropic charges 1.25x on the first write
    and 0.1x on subsequent reads — net positive at N>=2, which the swapped-pair
    runner always satisfies. `content_id` is accepted for API parity with the
    OpenAI judge; Anthropic's cache is keyed by the marked block's content hash,
    not by an explicit key.

    Never raises — SDK errors and parse failures both degrade to a tie verdict
    with the error captured in `reasons_for_winner` for audit trail.
    """
    del content_id  # cache is content-keyed on Anthropic
    # Docs: https://platform.claude.com/docs/en/build-with-claude/prompt-caching
    x_norm, y_norm = length_normalize(x, y)
    user_blocks: list[TextBlockParam] = [
        {
            "type": "text",
            "text": f"=== SOURCE ===\n{source}",
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": (
                "Evaluate EXTRACTION ALPHA and EXTRACTION BETA (order does not imply rank). "
                "Pick `X` for ALPHA, `Y` for BETA, or `tie`.\n\n"
                f"=== EXTRACTION X (ALPHA) ===\n{x_norm}\n\n"
                f"=== EXTRACTION Y (BETA) ===\n{y_norm}\n\n"
                "Reply in JSON only."
            ),
        },
    ]
    try:
        resp = await client.messages.create(
            model=JUDGE_ID,
            temperature=_TEMPERATURE,
            max_tokens=_MAX_TOKENS,
            system=system_prompt,
            messages=[{"role": "user", "content": user_blocks}],
        )
    except Exception as e:  # noqa: BLE001 — eval harness should not crash on SDK errors
        return parse_failure_verdict(JUDGE_ID, f"sdk_error: {e!r}")
    raw = "".join(b.text for b in resp.content if b.type == "text")
    cached = getattr(resp.usage, "cache_read_input_tokens", 0) or 0 if resp.usage else 0
    verdict = parse_judge_response(JUDGE_ID, _strip_code_fences(raw))
    return verdict.model_copy(update={"cached_tokens": cached})
