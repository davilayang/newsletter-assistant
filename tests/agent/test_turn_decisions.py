# tests/agent/test_turn_decisions.py
"""Pytest entry point for the DeepEval turn_decisions harness.

The actual runner + loader live in ``packages/eval/src/eval/merge_gates/turn_decisions/``;
YAML fixtures live in ``packages/eval/src/eval/merge_gates/turn_decisions/fixtures/``. This
file is a thin shim that adapts those into a parametrised pytest test so
pytest auto-discovery keeps working.

Run:
    uv run poe test-turn-decisions                          # all probes
    uv run poe test-turn-decisions-one newsletter_name      # by name (substring match)
    uv run poe test-turn-decisions-one stt                  # all STT probes

Requires: EVAL_MODEL + EVAL_API_KEY (configure in .env.eval).
"""

import os

import pytest

# Skip module entirely if eval config is missing — avoids collecting
# probes as skipped tests on plain `uv run poe test`.
if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
    pytest.skip(
        "EVAL_MODEL or EVAL_API_KEY not set (configure in .env.eval)",
        allow_module_level=True,
    )

from eval.merge_gates.turn_decisions import (
    load_probes,
    probe_ids,
    run_turn_decisions_test,
)  # noqa: E402

pytestmark = [pytest.mark.eval]

_ALL_PROBES = load_probes()

# Counters are module-level, so zero them at collection or a reported ratio
# would cover everything since the process started.
from eval._shared.prod_llm import reset_cache_stats  # noqa: E402

reset_cache_stats()


@pytest.mark.asyncio
@pytest.mark.parametrize("probe", _ALL_PROBES, ids=probe_ids(_ALL_PROBES))
async def test_turn_decisions(probe: dict, system_prompt: str, all_tools: list):
    """Run one YAML-defined probe through the eval runner."""
    await run_turn_decisions_test(probe, system_prompt, all_tools)


def teardown_module(module):  # noqa: ARG001
    """Report how much of the run's input was billed at the cached rate.

    Every probe shares the same system prompt + tool schemas prefix, so a
    healthy run should show most input tokens cached (90% cheaper). A low
    ratio means something is varying early in the request and silently
    disabling the cache.
    """
    import json

    from pathlib import Path

    from eval._shared.prod_llm import cache_stats

    s = cache_stats()
    if s["input"]:
        pct = 100.0 * s["cached"] / s["input"]
        line = f"prompt cache: {s['cached']:,}/{s['input']:,} input tokens cached ({pct:.0f}%)"
        print(f"\n{line}")
        # stdout from teardown is not captured in the json report, so persist it
        out = Path("results/cache_stats.json")
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({**s, "cached_pct": round(pct, 1)}, indent=1))
