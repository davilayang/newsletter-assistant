"""DB-write assertions over the tmp `sessions.db` + `raw_store.db`.

Two checks here (PR C scope):

- `check_ended_at_populated` — failure mode #3 (crash with `ended_at` NULL).
- `check_topic_attrs_populated_for_content` — failure mode #6 (sub-agent
  extraction fallback completes but writes no `topic_attrs` rows).
"""

import sqlite3

from eval.agent_session.assertions._result import AssertionResult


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


def check_topic_attrs_populated_for_content(
    conn: sqlite3.Connection, content_id: str
) -> AssertionResult:
    row = conn.execute(
        "SELECT COUNT(*) FROM topic_attrs " "WHERE content_id = ? AND valid_to IS NULL",
        (content_id,),
    ).fetchone()
    count = row[0] if row else 0
    if count == 0:
        return AssertionResult(
            passed=False,
            name="topic_attrs_populated",
            detail=f"no current topic_attrs rows for content_id={content_id!r}",
        )
    return AssertionResult(
        passed=True,
        name="topic_attrs_populated",
        detail=f"{count} current topic_attrs row(s) for content_id={content_id!r}",
    )
