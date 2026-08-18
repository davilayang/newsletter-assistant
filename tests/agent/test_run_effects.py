"""Pytest shim — parametrises one test per `run_effects` fixture.

Fixtures live in `packages/eval/src/eval/merge_gates/run_effects/fixtures/`. Each
YAML sets `mode: replay` (default) or `mode: llm` at the top level.

- **replay mode** runs fully offline — the YAML authors every assistant
  `tool_calls` and the runner dispatches them through the mock-tool
  dispatcher.
- **LLM mode** drives assistant `tool_calls` from a real LLM
  (`EVAL_MODEL` via the `OpenAIClient` adapter) against production tool
  schemas. Missing `EVAL_MODEL` / `EVAL_API_KEY` fails the fixture when the
  gate was run on purpose, and skips it otherwise.

Two prefixes mark fixtures that are expected to fail an assertion, with
opposite lifecycles: `selftest__` proves an assertion can still fire and must
fail forever, while `bug__` reproduces an open bug and passes only until that
bug is fixed. `runner.check_expectations` enforces both.
"""

from pathlib import Path

import pytest

from eval._shared.common import require_eval_config
from eval.merge_gates.run_effects.loader import fixture_ids, load_fixtures
from eval.merge_gates.run_effects.runner import (
    check_expectations,
    collect_assertions,
    run_fixture,
)

_FIXTURES = load_fixtures()


@pytest.mark.run_effects
@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", _FIXTURES, ids=fixture_ids(_FIXTURES))
async def test_run_effects_fixture(fixture: dict, tmp_path: Path, request):
    mode = fixture.get("mode", "replay")
    kwargs = {"tmp_dir": tmp_path}

    if mode == "llm":
        # Hard-fails when the gate was asked for by name (poe sets
        # EVAL_GATE_REQUIRED); skips only when a broader run swept it up.
        require_eval_config(f"run_effects fixture {fixture['name']!r}")
        from core.config import settings as _settings
        from core.prompts import get_prompt
        from eval.merge_gates.run_effects.llm_step import OpenAIClient

        all_tools = request.getfixturevalue("all_tools")
        kwargs.update(
            system_prompt=get_prompt("main_agent", _settings.main_agent_prompt_label),
            # The runner drives production's LLM, which takes the real
            # @function_tool objects and derives schemas itself — the same
            # path production uses. Passing pre-extracted JSON schemas here
            # would re-introduce a harness-built request.
            tool_schemas=all_tools,
            llm_client=OpenAIClient(),
        )

    try:
        result = await run_fixture(fixture, **kwargs)
    except ValueError as exc:
        if "turn_ordinal" in str(exc) or "has 0 call(s)" in str(exc):
            pytest.skip(
                f"fixture {fixture['name']!r} references a recorded session "
                f"missing from the local sessions.db: {exc}"
            )
        raise
    check_expectations(fixture, collect_assertions(fixture, result))
