"""Pytest shim — parametrises one test per `agent_session` fixture.

PR C runs in replay mode (no LLM call); fixtures live in
`packages/eval/src/eval/agent_session/fixtures/`. Fixture names prefixed
with `_inverse_` are special — they MUST fail at least one assertion,
proving the harness detects regressions through the fixture path
(not just unit-test mocks).
"""

from pathlib import Path

import pytest

from eval.agent_session.loader import fixture_ids, load_fixtures
from eval.agent_session.runner import collect_assertions, run_fixture

_FIXTURES = load_fixtures()


@pytest.mark.agent_session
@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", _FIXTURES, ids=fixture_ids(_FIXTURES))
async def test_agent_session_fixture(fixture: dict, tmp_path: Path):
    result = await run_fixture(fixture, tmp_dir=tmp_path)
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
