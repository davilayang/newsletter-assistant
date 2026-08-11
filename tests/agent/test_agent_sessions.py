"""Pytest shim — parametrises one test per `agent_session` fixture.

Fixtures live in `packages/eval/src/eval/merge_gates/agent_session/fixtures/`. Each
YAML sets `mode: replay` (default) or `mode: llm` at the top level.

- **replay mode** runs fully offline — the YAML authors every assistant
  `tool_calls` and the runner dispatches them through the mock-tool
  dispatcher.
- **LLM mode** drives assistant `tool_calls` from a real LLM
  (`EVAL_MODEL` via the `OpenAIClient` adapter) against production tool
  schemas. Skipped when `EVAL_MODEL` / `EVAL_API_KEY` are missing.

Fixture names prefixed with `_inverse_` are special — they MUST fail
at least one assertion, proving the harness detects regressions through
the fixture path (not just unit-test mocks).
"""

import os

from pathlib import Path

import pytest

from eval.merge_gates.agent_session.loader import fixture_ids, load_fixtures
from eval.merge_gates.agent_session.runner import collect_assertions, run_fixture

_FIXTURES = load_fixtures()


@pytest.mark.agent_session
@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", _FIXTURES, ids=fixture_ids(_FIXTURES))
async def test_agent_session_fixture(fixture: dict, tmp_path: Path, request):
    mode = fixture.get("mode", "replay")
    kwargs = {"tmp_dir": tmp_path}

    if mode == "llm":
        if not os.getenv("EVAL_MODEL") or not os.getenv("EVAL_API_KEY"):
            pytest.skip("LLM-mode fixture requires EVAL_MODEL + EVAL_API_KEY")
        from core.config import settings as _settings
        from core.prompts import get_prompt
        from eval.merge_gates.agent_session.llm_step import OpenAIClient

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
    assertions = collect_assertions(fixture, result)

    if fixture["name"].startswith("_inverse_"):
        failed = [a for a in assertions if not a.passed]
        assert failed, (
            f"inverse fixture {fixture['name']!r} expected at least one "
            f"assertion to fail; all {len(assertions)} passed."
        )
        return

    failed = [a for a in assertions if not a.passed]
    assert not failed, (
        f"fixture {fixture['name']!r} had {len(failed)} failed assertion(s): "
        + "; ".join(f"{a.name}: {a.detail}" for a in failed)
    )
