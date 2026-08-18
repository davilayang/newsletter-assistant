"""Session-lifecycle assertion over the tmp `sessions.db`.

One check: `check_ended_at_populated` — the session row carries an end
timestamp rather than NULL (the shape a crashed session leaves behind).

This module deliberately holds no assertion about rows the *agent* writes.
`run_effects` mocks at the tool boundary — `runner._replay_turns` sends
every `tool_calls` entry to `MockToolDispatcher` and the real tool body
never executes — so no agent-side DB write happens during a fixture run and
none can be asserted here. Coverage for those writes lives in unit tests
that call the tool path directly (e.g. `tests/agent/test_extract_content_topic_card.py`
asserts `topic_attrs` rows land in a tmp SQLite with only `core.llm` patched).
"""

import sqlite3

from eval.merge_gates.run_effects.assertions._result import AssertionResult


def check_ended_at_populated(
    conn: sqlite3.Connection, session_id: str
) -> AssertionResult:
    row = conn.execute(
        "SELECT ended_at FROM sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    if row is None:
        return AssertionResult(
            passed=False,
            name="ended_at_populated",
            detail=f"session {session_id!r} not found in sessions table",
        )
    if row[0] is None:
        return AssertionResult(
            passed=False,
            name="ended_at_populated",
            detail=f"session {session_id!r} has ended_at = NULL (session never closed cleanly)",
        )
    return AssertionResult(
        passed=True,
        name="ended_at_populated",
        detail=f"session {session_id!r} ended_at = {row[0]!r}",
    )
