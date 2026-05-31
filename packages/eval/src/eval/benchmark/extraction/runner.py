"""A/B orchestrator — runs prompt A and prompt B over the golden set, judges each pair.

Mandatory mitigations per spec §5.2 / §5.3:
- Two judges from different model families (gpt-4.1 + claude-sonnet-4-6).
- Position randomisation + swapped-pair voting (each pair judged twice with
  X/Y order flipped; only consistent winners count).
"""

from __future__ import annotations

import asyncio
import sqlite3

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .extract import extract
from .judges.base import DEFAULT_JUDGE_PROMPT_VERSION, get_judge_system_prompt
from .schema import ABVerdict, ExtractionResult, GoldenItem, JudgeVerdict

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic
    from openai import AsyncOpenAI


def _content_type_from_source_key(source_key: str) -> str:
    if source_key in ("youtube",):
        return "youtube"
    if source_key in ("super_data_science", "podcast"):
        return "podcast"
    if source_key in ("the_batch", "the batch", "tldr", "tldr_data"):
        return "digest"
    return "article"


def load_source(content_id: str, db_path: Path) -> tuple[str, str]:
    """Returns (content_md, source_key). Opens raw_store.db read-only."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT content_md, source_key FROM contents WHERE content_id = ?",
            (content_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise KeyError(f"content_id not in raw_store: {content_id}")
    content_md, source_key = row
    if not content_md or not content_md.strip():
        raise ValueError(f"empty content_md for {content_id}")
    return content_md, source_key


JudgeFn = Callable[..., Awaitable[JudgeVerdict]]


async def judge_swapped_pair(
    *,
    judge_fn: JudgeFn,
    judge_client,  # noqa: ANN001 — provider-specific
    source: str,
    a_text: str,
    b_text: str,
    system_prompt: str,
    content_id: str,
) -> tuple[JudgeVerdict, JudgeVerdict]:
    """Run the judge twice with X/Y swapped. Returns (run_AB, run_BA)."""
    ab, ba = await asyncio.gather(
        judge_fn(
            judge_client,
            source=source,
            x=a_text,
            y=b_text,
            system_prompt=system_prompt,
            content_id=content_id,
        ),
        judge_fn(
            judge_client,
            source=source,
            x=b_text,
            y=a_text,
            system_prompt=system_prompt,
            content_id=content_id,
        ),
    )
    return ab, ba


def _resolve_winner_variant(verdict: JudgeVerdict, x_is: str) -> str:
    """Map the judge's X/Y winner to A/B/tie given which variant played X."""
    if verdict.winner == "tie":
        return "tie"
    is_x_winner = verdict.winner == "X"
    plays_x = x_is == "A"
    return "A" if (is_x_winner == plays_x) else "B"


def _summarise_ab(
    *,
    content_id: str,
    a_label: str,
    b_label: str,
    judge_ids: list[str],
    swapped_pairs: list[tuple[JudgeVerdict, JudgeVerdict]],
) -> ABVerdict:
    """Aggregate raw verdicts into A/B/tie tally + consistent-winner verdict.

    Only a (judge, swapped-pair) that votes the same winner in BOTH orderings
    counts as a real win for that judge. Disagreements between AB and BA in
    the same judge are ties (position-bias evidence).
    """
    raw: list[JudgeVerdict] = []
    a_wins = b_wins = ties = 0
    consistent_per_judge: list[str] = []
    for ab, ba in swapped_pairs:
        raw.extend([ab, ba])
        ab_winner = _resolve_winner_variant(ab, x_is="A")
        ba_winner = _resolve_winner_variant(ba, x_is="B")
        if ab_winner == ba_winner and ab_winner != "tie":
            consistent_per_judge.append(ab_winner)
            if ab_winner == "A":
                a_wins += 1
            else:
                b_wins += 1
        else:
            ties += 1
            consistent_per_judge.append("tie")

    if all(w == "A" for w in consistent_per_judge):
        consistent: str = "A"
    elif all(w == "B" for w in consistent_per_judge):
        consistent = "B"
    elif all(w == "tie" for w in consistent_per_judge):
        consistent = "tie"
    else:
        consistent = "inconsistent"

    return ABVerdict(
        content_id=content_id,
        a_label=a_label,
        b_label=b_label,
        judges=judge_ids,
        raw_verdicts=raw,
        a_wins=a_wins,
        b_wins=b_wins,
        ties=ties,
        consistent_winner=consistent,  # type: ignore[arg-type]
    )


async def run_ab_for_item(
    *,
    item: GoldenItem,
    db_path: Path,
    a_label: str,
    b_label: str,
    a_prompt: str,
    b_prompt: str,
    openai_client: "AsyncOpenAI",
    anthropic_client: "AsyncAnthropic | None" = None,
    judge_prompt_version: str = DEFAULT_JUDGE_PROMPT_VERSION,
) -> tuple[ExtractionResult, ExtractionResult, ABVerdict]:
    """End-to-end A/B for one golden item:
    1. Load source
    2. Extract with prompt A and prompt B in parallel
    3. Judge with all configured judges, swapped-pair each (using `judge_prompt_version`)
    4. Aggregate
    """
    from .judges.openai_judge import (
        JUDGE_ID as OPENAI_JUDGE_ID,
    )
    from .judges.openai_judge import (
        judge_pairwise as openai_judge,
    )

    content_md, source_key = load_source(item.content_id, db_path)
    content_type = _content_type_from_source_key(source_key)
    judge_system_prompt = get_judge_system_prompt(judge_prompt_version)

    # Step 2: parallel extraction.
    a_result, b_result = await asyncio.gather(
        extract(
            openai_client,
            content=content_md,
            content_type=content_type,
            prompt=a_prompt,
            prompt_label=a_label,
            content_id=item.content_id,
        ),
        extract(
            openai_client,
            content=content_md,
            content_type=content_type,
            prompt=b_prompt,
            prompt_label=b_label,
            content_id=item.content_id,
        ),
    )

    # Step 3: judges (swapped pair each).
    pair_jobs: list[tuple[str, Awaitable[tuple[JudgeVerdict, JudgeVerdict]]]] = [
        (
            OPENAI_JUDGE_ID,
            judge_swapped_pair(
                judge_fn=openai_judge,
                judge_client=openai_client,
                source=content_md,
                a_text=a_result.text,
                b_text=b_result.text,
                system_prompt=judge_system_prompt,
                content_id=item.content_id,
            ),
        )
    ]
    if anthropic_client is not None:
        from .judges.anthropic_judge import (
            JUDGE_ID as ANTHROPIC_JUDGE_ID,
        )
        from .judges.anthropic_judge import (
            judge_pairwise as anthropic_judge,
        )

        pair_jobs.append(
            (
                ANTHROPIC_JUDGE_ID,
                judge_swapped_pair(
                    judge_fn=anthropic_judge,
                    judge_client=anthropic_client,
                    source=content_md,
                    a_text=a_result.text,
                    b_text=b_result.text,
                    system_prompt=judge_system_prompt,
                    content_id=item.content_id,
                ),
            )
        )

    judge_ids = [jid for jid, _ in pair_jobs]
    pairs = await asyncio.gather(*(job for _, job in pair_jobs))

    summary = _summarise_ab(
        content_id=item.content_id,
        a_label=a_label,
        b_label=b_label,
        judge_ids=judge_ids,
        swapped_pairs=pairs,
    )
    return a_result, b_result, summary
