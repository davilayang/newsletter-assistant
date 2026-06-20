"""Agent-session YAML fixture loader.

Loads YAML files from `agent_session/fixtures/` and returns a flat list of
fixture dicts. Schema is a superset of `llm_probe` (see
`agent_session/README.md` for the new keys: `mock_tools`,
`tool_argument_shape`, `db_assert`, `session_assert`, `turn_shape`,
`resilience`).

`resolve_recorded_result(...)` is the canned-result lookup contract — the
*signature* ships in PR C so fixture authors writing `from_session: <id>`
get a visible `NotImplementedError` rather than a silent empty result. The
implementation lands in PR E (reads `sessions.db.core_llm_calls` from the
referenced session).
"""

from pathlib import Path
from typing import Any

import yaml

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
    *, tool_name: str, session_id: str, turn_ordinal: int
) -> str:
    raise NotImplementedError(
        "from_session: lookup wired in PR E; use inline literal in "
        "mock_tools.<tool_name>.result for now "
        f"(requested {tool_name=} {session_id=} {turn_ordinal=})"
    )
