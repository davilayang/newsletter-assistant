"""CLI entry point for the extraction-prompt A/B eval.

Examples
--------
Smoke-test (1 fixture item, openai judge only — no anthropic key needed):

    uv run python -m scripts.run_extraction_eval \\
        --a current --b candidate_v1 --limit 1 --no-anthropic

Full A/B against the dev split, both judges:

    uv run python -m scripts.run_extraction_eval \\
        --a current --b candidate_v1 --split dev

Output (in `results/extraction_eval/<timestamp>_<a>_vs_<b>.{json,md}`):
- `.json` — machine-readable full results for diffing across runs
- `.md`   — human-readable per-item review log (extractions + each judge's reasoning), the file to skim when validating a re-run

Plus pretty-printed per-item summary to stdout (add `--verbose` to see reasoning fields live).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from datetime import UTC, datetime
from pathlib import Path

import yaml

from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

# Add packages/eval to path for direct module import without install
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "packages" / "eval" / "src"))

from eval.benchmark.extraction import GoldenItem  # noqa: E402
from eval.benchmark.extraction.card_scorers import (  # noqa: E402
    aggregate_hook_lengths,
    extract_topic_card_dict,
)
from eval.benchmark.extraction.prompts import get_prompt  # noqa: E402
from eval.benchmark.extraction.runner import run_ab_for_item  # noqa: E402
from eval.benchmark.extraction.scorers import adaptive_shape_score  # noqa: E402

DEFAULT_FIXTURE = (
    REPO_ROOT
    / "packages"
    / "eval"
    / "src"
    / "eval"
    / "benchmark"
    / "extraction"
    / "fixtures"
    / "extraction_golden.yaml"
)
DEFAULT_DB = REPO_ROOT / "data" / "raw_store.db"
DEFAULT_RESULTS_DIR = REPO_ROOT / "results" / "extraction_eval"


def load_fixture(path: Path) -> list[GoldenItem]:
    raw = yaml.safe_load(path.read_text())
    return [GoldenItem(**i) for i in raw["items"]]


async def main_async(args: argparse.Namespace) -> int:
    fixture = load_fixture(args.fixture)
    items = [i for i in fixture if i.split == args.split]
    if args.limit:
        items = items[: args.limit]
    if not items:
        print(f"No fixture items match split={args.split!r}", file=sys.stderr)
        return 1

    print(f"Running A/B for {len(items)} items: split={args.split} a={args.a} b={args.b}")
    print("Judges: openai" + ("" if args.no_anthropic else " + anthropic") + f" (prompt {args.judge_prompt})")
    print()

    a_prompt = get_prompt(args.a)
    b_prompt = get_prompt(args.b)

    # max_retries=3 + per-call timeout=60 — guards against transient 5xx / rate-limit
    # surfaces and stalled judge calls that would otherwise hang the run.
    openai_client = AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"], max_retries=3, timeout=60.0
    )
    anthropic_client = (
        None
        if args.no_anthropic
        else AsyncAnthropic(
            api_key=os.environ["ANTHROPIC_API_KEY"], max_retries=3, timeout=60.0
        )
    )

    per_item: list[dict] = []
    a_cards: list[dict] = []
    b_cards: list[dict] = []
    for i, item in enumerate(items, 1):
        print(f"[{i}/{len(items)}] {item.content_id[:80]}")
        try:
            a_result, b_result, verdict = await run_ab_for_item(
                item=item,
                db_path=args.db,
                a_label=args.a,
                b_label=args.b,
                a_prompt=a_prompt,
                b_prompt=b_prompt,
                openai_client=openai_client,
                anthropic_client=anthropic_client,
                judge_prompt_version=args.judge_prompt,
            )
        except Exception as e:
            print(f"  FAILED: {e!r}")
            per_item.append({"content_id": item.content_id, "error": repr(e)})
            continue

        a_score, a_violations = adaptive_shape_score(a_result.text, item)
        b_score, b_violations = adaptive_shape_score(b_result.text, item)
        a_card = extract_topic_card_dict(a_result.text)
        b_card = extract_topic_card_dict(b_result.text)
        if a_card is not None:
            a_cards.append(a_card)
        if b_card is not None:
            b_cards.append(b_card)
        a_hit = a_result.cached_tokens / max(a_result.input_tokens, 1)
        b_hit = b_result.cached_tokens / max(b_result.input_tokens, 1)
        judge_cache_hits = [
            v.cached_tokens for v in verdict.raw_verdicts if v.cached_tokens > 0
        ]
        judge_hit_str = (
            f" judge_cache={sum(judge_cache_hits)} tok" if judge_cache_hits else ""
        )

        print(
            f"  A ({args.a:>14}): {a_result.output_tokens:>4} tok / "
            f"{a_result.duration_ms:>5.0f}ms / cache={a_hit:.0%}  shape={a_score:.2f}"
        )
        print(
            f"  B ({args.b:>14}): {b_result.output_tokens:>4} tok / "
            f"{b_result.duration_ms:>5.0f}ms / cache={b_hit:.0%}  shape={b_score:.2f}"
        )
        print(
            f"  Judge verdict: A={verdict.a_wins} B={verdict.b_wins} ties={verdict.ties}"
            f"  → {verdict.consistent_winner}{judge_hit_str}"
        )
        if a_violations:
            print(f"    A shape violations: {a_violations}")
        if b_violations:
            print(f"    B shape violations: {b_violations}")
        if args.verbose:
            for raw in verdict.raw_verdicts:
                if raw.reasoning:
                    print(f"    [{raw.judge_id} → {raw.winner} ({raw.confidence})] {raw.reasoning}")
                else:
                    short_reasons = "; ".join(raw.reasons_for_winner[:2])
                    print(f"    [{raw.judge_id} → {raw.winner} ({raw.confidence})] {short_reasons}")
        print()

        per_item.append(
            {
                "content_id": item.content_id,
                "source_key": item.source_key,
                "a": {
                    "label": args.a,
                    "text": a_result.text,
                    "input_tokens": a_result.input_tokens,
                    "output_tokens": a_result.output_tokens,
                    "cached_tokens": a_result.cached_tokens,
                    "duration_ms": a_result.duration_ms,
                    "shape_score": a_score,
                    "shape_violations": a_violations,
                },
                "b": {
                    "label": args.b,
                    "text": b_result.text,
                    "input_tokens": b_result.input_tokens,
                    "output_tokens": b_result.output_tokens,
                    "cached_tokens": b_result.cached_tokens,
                    "duration_ms": b_result.duration_ms,
                    "shape_score": b_score,
                    "shape_violations": b_violations,
                },
                "verdict": verdict.model_dump(),
            }
        )

    # Aggregate.
    a_consistent = sum(1 for x in per_item if x.get("verdict", {}).get("consistent_winner") == "A")
    b_consistent = sum(1 for x in per_item if x.get("verdict", {}).get("consistent_winner") == "B")
    inconsistent = sum(
        1 for x in per_item if x.get("verdict", {}).get("consistent_winner") == "inconsistent"
    )
    ties = sum(1 for x in per_item if x.get("verdict", {}).get("consistent_winner") == "tie")
    print("=" * 70)
    print(f"AGGREGATE (n={len(per_item)}): A={a_consistent} B={b_consistent} tie={ties} inconsistent={inconsistent}")

    a_hook_agg = aggregate_hook_lengths(a_cards) if a_cards else {}
    b_hook_agg = aggregate_hook_lengths(b_cards) if b_cards else {}
    if a_hook_agg or b_hook_agg:
        threshold = next(
            (v.threshold for v in (*a_hook_agg.values(), *b_hook_agg.values())), 8
        )
        attrs = sorted(set(a_hook_agg) | set(b_hook_agg))
        print(
            f"\nHOOK LENGTH per attribute (threshold ≤{threshold} words, "
            f"A_cards={len(a_cards)}/{len(per_item)} "
            f"B_cards={len(b_cards)}/{len(per_item)}):"
        )
        print(f"  {'attribute':<24} {'A median':>10} {'A pass':>8} {'B median':>10} {'B pass':>8}")
        for attr in attrs:
            a = a_hook_agg.get(attr)
            b = b_hook_agg.get(attr)
            a_med = f"{a.median_word_count:.1f}" if a else "—"
            a_pass = f"{a.pass_rate:.0%}" if a else "—"
            b_med = f"{b.median_word_count:.1f}" if b else "—"
            b_pass = f"{b.pass_rate:.0%}" if b else "—"
            print(f"  {attr:<24} {a_med:>10} {a_pass:>8} {b_med:>10} {b_pass:>8}")

    # Save full results.
    DEFAULT_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    aggregate = {
        "n": len(per_item),
        "a_consistent": a_consistent,
        "b_consistent": b_consistent,
        "ties": ties,
        "inconsistent": inconsistent,
        "hook_lengths": {
            "a": {
                k: {
                    "n": v.n,
                    "median": v.median_word_count,
                    "pass_rate": v.pass_rate,
                    "threshold": v.threshold,
                }
                for k, v in a_hook_agg.items()
            },
            "b": {
                k: {
                    "n": v.n,
                    "median": v.median_word_count,
                    "pass_rate": v.pass_rate,
                    "threshold": v.threshold,
                }
                for k, v in b_hook_agg.items()
            },
        },
    }
    json_path = DEFAULT_RESULTS_DIR / f"{ts}_{args.a}_vs_{args.b}_judge-{args.judge_prompt}.json"
    json_path.write_text(
        json.dumps(
            {
                "a": args.a,
                "b": args.b,
                "split": args.split,
                "judge_prompt_version": args.judge_prompt,
                "items": per_item,
                "aggregate": aggregate,
            },
            indent=2,
        )
    )
    md_path = DEFAULT_RESULTS_DIR / f"{ts}_{args.a}_vs_{args.b}_judge-{args.judge_prompt}.md"
    md_path.write_text(
        _render_markdown_report(
            args.a, args.b, args.split, args.judge_prompt, ts, per_item, aggregate
        )
    )
    print(f"\nFull results: {json_path}")
    print(f"Review log:   {md_path}")
    return 0


def _render_markdown_report(
    a_label: str,
    b_label: str,
    split: str,
    judge_prompt_version: str,
    ts: str,
    per_item: list[dict],
    aggregate: dict,
) -> str:
    """Render a per-item review log: extractions + each judge's reasoning side-by-side.

    Designed to be skimmed in any markdown viewer (IDE, browser, GitHub) rather than
    grepped from JSON. One file per run pairs with the `.json` for the same timestamp.
    """
    lines: list[str] = []
    lines.append(f"# Extraction A/B review — {a_label} vs {b_label}")
    lines.append("")
    lines.append(f"- Timestamp: `{ts}`")
    lines.append(f"- Split: `{split}`")
    lines.append(f"- Judge prompt: `{judge_prompt_version}`")
    lines.append(
        f"- Aggregate (n={aggregate['n']}): "
        f"**A={aggregate['a_consistent']}** · **B={aggregate['b_consistent']}** · "
        f"tie={aggregate['ties']} · inconsistent={aggregate['inconsistent']}"
    )
    lines.append("")
    lines.append("---")
    lines.append("")

    for i, item in enumerate(per_item, 1):
        if "error" in item:
            lines.append(f"## {i}. {item['content_id']} — FAILED")
            lines.append("")
            lines.append(f"`{item['error']}`")
            lines.append("")
            continue
        a, b = item["a"], item["b"]
        verdict = item["verdict"]
        lines.append(f"## {i}. `{item['content_id']}`")
        lines.append("")
        lines.append(
            f"- Source: `{item['source_key']}` · "
            f"**Consistent winner: {verdict['consistent_winner']}** "
            f"(A={verdict['a_wins']} B={verdict['b_wins']} ties={verdict['ties']})"
        )
        lines.append(
            f"- A `{a_label}`: {a['output_tokens']} tok / {a['duration_ms']:.0f}ms · "
            f"shape={a['shape_score']:.2f}"
            + (f" · violations: {a['shape_violations']}" if a["shape_violations"] else "")
        )
        lines.append(
            f"- B `{b_label}`: {b['output_tokens']} tok / {b['duration_ms']:.0f}ms · "
            f"shape={b['shape_score']:.2f}"
            + (f" · violations: {b['shape_violations']}" if b["shape_violations"] else "")
        )
        lines.append("")
        lines.append("### Judge reasoning")
        lines.append("")
        for raw in verdict["raw_verdicts"]:
            reason = raw.get("reasoning") or "; ".join(raw.get("reasons_for_winner", [])[:2])
            lines.append(
                f"- **{raw['judge_id']} → {raw['winner']}** ({raw['confidence']}): {reason}"
            )
        lines.append("")
        lines.append("### Extractions")
        lines.append("")
        lines.append(f"#### A — `{a_label}`")
        lines.append("```")
        lines.append(a["text"])
        lines.append("```")
        lines.append("")
        lines.append(f"#### B — `{b_label}`")
        lines.append("```")
        lines.append(b["text"])
        lines.append("```")
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Extraction-prompt A/B eval")
    p.add_argument("--a", default="current", help="Prompt label for variant A")
    p.add_argument("--b", default="candidate_v1", help="Prompt label for variant B")
    p.add_argument(
        "--split",
        default="dev",
        choices=["dev", "held_out", "adversarial"],
        help="Fixture split to run",
    )
    p.add_argument("--limit", type=int, default=0, help="Cap items (0 = no cap)")
    p.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument(
        "--no-anthropic",
        action="store_true",
        help="Skip the anthropic judge (single-judge mode for smoke tests)",
    )
    p.add_argument(
        "--verbose",
        action="store_true",
        help="Print each judge's reasoning per item (CoT field) for spot-checking",
    )
    p.add_argument(
        "--judge-prompt",
        default="v1",
        help="Judge prompt version: v1 (engine-v2-era rubric — disqualifier + 4 proxy tiebreakers, default) | v2 (F15 user-value rubric — recall/first-encounter/multi-turn questions). Files under packages/eval/src/eval/benchmark/extraction/judges/system_prompts/judge_<v>.txt",
    )
    return p.parse_args()


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
