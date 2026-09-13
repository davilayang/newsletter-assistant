"""Agent-session YAML fixture loader.

Loads YAML files from `run_effects/fixtures/` and returns a flat list of
fixture dicts. Schema is a superset of `turn_decisions` (see
`run_effects/README.md` for the new keys: `mock_tools`,
`session_assert`, `resilience`, `cases` — the last expands one fixture
into several via `_expand_cases`, each case overriding a subset of the
base fixture's fields).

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


ASSERTION_KEYS: tuple[str, ...] = (
    "response_must_not_contain",
    "session_assert.ttft_p90_under_ms",
    "resilience.tool_retry_count",
)
"""Every opt-in assertion `runner.collect_assertions` can perform, named by the
YAML key that switches it on. Dotted names are `<block>.<key>`; bare names are
top-level blocks whose presence is itself the opt-in. `tool_result_non_empty`
and `all_tool_calls_mocked` are absent because they always run.

Keep in step with the `.get(...)` chain in `runner.collect_assertions`. Two
things read this tuple: `load_fixtures` rejects any fixture declaring a key
missing from it (a misspelled key would otherwise skip its check and still
report green), and `tests/eval/test_run_effects_assertion_wiring.py` fails when
an entry here is used by no fixture (a checker nothing exercises)."""


def assertion_keys_in(fixture: dict[str, Any]) -> set[str]:
    """The `ASSERTION_KEYS` entries this fixture opts into.

    Truthiness, not presence — matching how `runner.collect_assertions` opts
    in, so a key declared with a falsy value is not counted as exercising its
    checker. `load_fixtures` rejects that shape outright; this keeps the two
    in agreement for a fixture dict built in a test.
    """
    used: set[str] = set()
    for key in ASSERTION_KEYS:
        block, _, leaf = key.partition(".")
        if not leaf:
            if fixture.get(block):
                used.add(key)
        elif (fixture.get(block) or {}).get(leaf):
            used.add(key)
    return used


_NON_ASSERTION_KEYS = frozenset(
    {
        "name",
        "description",
        "cases",
        "policy_ids",
        "mode",
        "turns",
        "mock_tools",
    }
)
"""Top-level fixture keys that configure the run rather than assert on it.
Together with the bare names in `ASSERTION_KEYS` this is the complete set of
keys a fixture may declare — anything else is a misspelling."""


def _reject_unknown_assertion_keys(fixture: dict[str, Any], source: Path) -> None:
    known_top = _NON_ASSERTION_KEYS | {k.partition(".")[0] for k in ASSERTION_KEYS}
    unknown_top = set(fixture) - known_top
    if unknown_top:
        raise ValueError(
            f"{source.name}: fixture {fixture.get('name')!r} declares unknown "
            f"top-level key(s) {sorted(unknown_top)}. Nothing reads them, so a "
            f"misspelled assertion here is silently skipped and the fixture still "
            f"reports green. Known: {sorted(known_top)}."
        )

    bare_off = sorted(
        key
        for key in ASSERTION_KEYS
        if "." not in key and key in fixture and not fixture[key]
    )
    if bare_off:
        raise ValueError(
            f"{source.name}: fixture {fixture.get('name')!r} declares {bare_off} "
            f"with a falsy value. The runner opts in on truthiness, so these "
            f"assert nothing while reading as though they do. Omit the key instead."
        )

    known_leaves: dict[str, set[str]] = {}
    for key in ASSERTION_KEYS:
        block, _, leaf = key.partition(".")
        if leaf:
            known_leaves.setdefault(block, set()).add(leaf)
    for block, known in known_leaves.items():
        declared = fixture.get(block) or {}
        unknown = set(declared) - known
        if unknown:
            raise ValueError(
                f"{source.name}: fixture {fixture.get('name')!r} declares "
                f"unknown {block} key(s) {sorted(unknown)}. The runner opts in by "
                f"reading these keys by name, so a misspelling silently skips the "
                f"check and still reports green. Known: {sorted(known)}."
            )
        off = sorted(leaf for leaf, value in declared.items() if not value)
        if off:
            raise ValueError(
                f"{source.name}: fixture {fixture.get('name')!r} declares "
                f"{block} key(s) {off} with a falsy value. The runner opts in on "
                f"truthiness, so these assert nothing while reading as though they "
                f"do. Omit the key instead."
            )


def _expand_cases(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    """One fixture per entry in `cases:`, plus the base itself.

    A case is a shallow override: every key it declares REPLACES the base's key
    outright rather than merging into it, so a case that varies `mock_tools`
    restates that block whole. Shallow because a half-merged mock block is the
    kind of thing that reads correct and dispatches wrong; YAML anchors share the
    common part when the restatement is long.

    Deliberately not `turn_decisions`' `variations`, which substitutes only the
    last user turn. That shape cannot express a case whose obstacle is a
    different tool result — which is most of what varies on this surface.
    """
    cases = fixture.get("cases") or []
    base = {k: v for k, v in fixture.items() if k != "cases"}
    expanded = [base]
    for case in cases:
        name = case.get("name")
        if not name:
            raise ValueError(
                f"fixture {base.get('name')!r} has a case with no `name:`. Cases "
                f"are addressed as `<fixture>::<case>` by the -one runner and in "
                f"failure output, so an unnamed one cannot be reported or rerun."
            )
        expanded.append({**base, **case, "name": f"{base['name']}::{name}"})
    return expanded


def load_fixtures(fixtures_dir: Path | str | None = None) -> list[dict[str, Any]]:
    base = Path(fixtures_dir) if fixtures_dir else _DEFAULT_FIXTURES_DIR
    fixtures: list[dict[str, Any]] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        loaded = yaml.safe_load(yaml_file.read_text()) or []
        for fixture in loaded:
            # Validate the EXPANSION, not the base. A case override is merged in
            # as top-level fixture keys, so a block indented one level short
            # inside a case lands as a bogus top-level key — and checking only
            # the base would never see it. Found that way on 2026-09-12: a
            # misindented `ask_about_content` mock loaded clean and silently did
            # not exist.
            for expanded in _expand_cases(fixture):
                _reject_unknown_assertion_keys(expanded, yaml_file)
                fixtures.append(expanded)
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
