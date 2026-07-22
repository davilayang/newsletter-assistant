# tests/agent/test_llm_probes.py
"""Pytest entry point for the DeepEval llm_probe harness.

The actual runner + loader live in ``packages/eval/src/eval/merge_gates/llm_probe/``;
YAML fixtures live in ``packages/eval/src/eval/merge_gates/llm_probe/fixtures/``. This
file is a thin shim that adapts those into a parametrised pytest test so
pytest auto-discovery keeps working.

Run:
    uv run poe test-llm-probe                          # all probes
    uv run poe test-llm-probe-one newsletter_name      # by name (substring match)
    uv run poe test-llm-probe-one stt                  # all STT probes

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

from eval.merge_gates.llm_probe import (
    load_probes,
    probe_ids,
    run_llm_probe_test,
)  # noqa: E402

pytestmark = [pytest.mark.eval]

_ALL_PROBES = load_probes()


@pytest.mark.asyncio
@pytest.mark.parametrize("probe", _ALL_PROBES, ids=probe_ids(_ALL_PROBES))
async def test_llm_probe(probe: dict, system_prompt: str, all_tools: list):
    """Run one YAML-defined probe through the eval runner."""
    await run_llm_probe_test(probe, system_prompt, all_tools)
