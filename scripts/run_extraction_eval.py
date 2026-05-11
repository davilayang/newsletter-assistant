"""CLI entry point for the extraction-prompt A/B eval.

Examples
--------
Smoke-test (1 fixture item, openai judge only — no anthropic key needed):

    uv run python -m scripts.run_extraction_eval \\
        --a current --b candidate_v1 --limit 1 --no-anthropic

Full A/B against the dev split, both judges:

    uv run python -m scripts.run_extraction_eval \\
        --a current --b candidate_v1 --split dev

Output: pretty-printed per-item verdicts to stdout, full JSON to
`results/extraction_eval/<timestamp>_<a>_vs_<b>.json` for diffing across runs.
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
from eval.benchmark.extraction.prompts import get_prompt  # noqa: E402
from eval.benchmark.extraction.runner import run_ab_for_item  # noqa: E402
from eval.benchmark.extraction.scorers import adaptive_shape_score  # noqa: E402

DEFAULT_FIXTURE = REPO_ROOT / "tests" / "eval" / "fixtures" / "extraction_golden.yaml"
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
    print("Judges: openai" + ("" if args.no_anthropic else " + anthropic"))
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
            )
        except Exception as e:
            print(f"  FAILED: {e!r}")
            per_item.append({"content_id": item.content_id, "error": repr(e)})
            continue

        a_score, a_violations = adaptive_shape_score(a_result.text, item)
        b_score, b_violations = adaptive_shape_score(b_result.text, item)

        print(f"  A ({args.a:>14}): {a_result.output_tokens:>4} tok / {a_result.duration_ms:>5.0f}ms  shape={a_score:.2f}")
        print(f"  B ({args.b:>14}): {b_result.output_tokens:>4} tok / {b_result.duration_ms:>5.0f}ms  shape={b_score:.2f}")
        print(f"  Judge verdict: A={verdict.a_wins} B={verdict.b_wins} ties={verdict.ties}  → {verdict.consistent_winner}")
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
                    "duration_ms": a_result.duration_ms,
                    "shape_score": a_score,
                    "shape_violations": a_violations,
                },
                "b": {
                    "label": args.b,
                    "text": b_result.text,
                    "input_tokens": b_result.input_tokens,
                    "output_tokens": b_result.output_tokens,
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

    # Save full results.
    DEFAULT_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = DEFAULT_RESULTS_DIR / f"{ts}_{args.a}_vs_{args.b}.json"
    out_path.write_text(
        json.dumps(
            {
                "a": args.a,
                "b": args.b,
                "split": args.split,
                "items": per_item,
                "aggregate": {
                    "n": len(per_item),
                    "a_consistent": a_consistent,
                    "b_consistent": b_consistent,
                    "ties": ties,
                    "inconsistent": inconsistent,
                },
            },
            indent=2,
        )
    )
    print(f"\nFull results: {out_path}")
    return 0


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
    return p.parse_args()


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
