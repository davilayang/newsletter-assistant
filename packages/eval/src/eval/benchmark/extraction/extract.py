"""Extraction caller — runs a prompt over source content via OpenAI."""

from __future__ import annotations

import time

from openai import AsyncOpenAI

from .schema import ExtractionResult

EXTRACTION_MODEL = "gpt-4.1-mini"
"""Same model the production sub_agent fallback uses (`config/models.yaml`).

Pinned here so the eval mirrors what production extracts, not what a stronger
model would extract. If production swaps to a different model, update here
and re-baseline.
"""

EXTRACTION_TEMPERATURE = 0.3
"""Pinned to match production sub_agent settings, NOT 0.0. The eval mirrors what
production extracts, including its temperature; reproducibility within the eval
is bought via two judges + swapped pairs, not via T=0."""

EXTRACTION_MAX_TOKENS = 2000


async def extract(
    client: AsyncOpenAI,
    *,
    content: str,
    content_type: str,
    prompt: str,
    prompt_label: str,
    content_id: str,
) -> ExtractionResult:
    """Run one extraction call. Caller passes content_type per spec §4.1 #1."""
    t0 = time.perf_counter()
    # prompt_cache_key is a routing hint; the underlying prefix-cache match is
    # automatic on identical prefixes (system + stable user-message head).
    # Docs: https://developers.openai.com/api/docs/guides/prompt-caching
    resp = await client.chat.completions.create(
        model=EXTRACTION_MODEL,
        temperature=EXTRACTION_TEMPERATURE,
        max_completion_tokens=EXTRACTION_MAX_TOKENS,
        prompt_cache_key=f"bench::extract::{content_id}::{prompt_label}",
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"[content_type: {content_type}]\n\n{content}"},
        ],
    )
    dt_ms = (time.perf_counter() - t0) * 1000
    cached = (
        getattr(getattr(resp.usage, "prompt_tokens_details", None), "cached_tokens", 0)
        or 0
        if resp.usage
        else 0
    )
    return ExtractionResult(
        content_id=content_id,
        prompt_label=prompt_label,
        text=resp.choices[0].message.content or "",
        input_tokens=resp.usage.prompt_tokens if resp.usage else 0,
        output_tokens=resp.usage.completion_tokens if resp.usage else 0,
        duration_ms=dt_ms,
        model=EXTRACTION_MODEL,
        cached_tokens=cached,
    )
