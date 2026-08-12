"""Agent-session YAML fixture loader.

Loads YAML files from `run_effects/fixtures/` and returns a flat list of
fixture dicts. Schema is a superset of `turn_decisions` (see
`run_effects/README.md` for the new keys: `mock_tools`,
`tool_argument_shape`, `db_assert`, `session_assert`, `turn_shape`,
`resilience`).

`resolve_recorded_result(...)` reads the N-th `core_llm_calls.output` row
for the given `caller_name` from the supplied `sessions.db`. Scope is
sub-agent calls only (`extract_content`, `ask_about_content`,
`profile_processor`, `summarize`, MCP extraction-cache) — those persist
through `core.llm.invoke._emit_telemetry`'s chokepoint into
`core_llm_calls`. Voice-loop tool result lookup from `tool_calls` is not
in scope.
"""

from pathlib import Path
from typing import Any

import yaml

from knowledge import session_store

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def load_fixtures(fixtures_dir: Path | str | None = None) -> list[dict[str, Any]]:
    base = Path(fixtures_dir) if fixtures_dir else _DEFAULT_FIXTURES_DIR
    fixtures: list[dict[str, Any]] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        fixtures.extend(yaml.safe_load(yaml_file.read_text()) or [])
    return fixtures


def fixture_ids(fixtures: list[dict[str, Any]]) -> list[str]:
    return [f["name"] for f in fixtures]


def resolve_recorded_result(
    *,
    tool_name: str,
    session_id: str,
    turn_ordinal: int,
    db_path: Path | None = None,
) -> str:
    rows = session_store.get_core_llm_calls(
        session_id, caller_name=tool_name, db_path=db_path
    )
    if turn_ordinal < 1 or turn_ordinal > len(rows):
        raise ValueError(
            f"turn_ordinal {turn_ordinal} out of range; "
            f"session {session_id!r} caller {tool_name!r} has {len(rows)} call(s)"
        )
    return rows[turn_ordinal - 1].output
