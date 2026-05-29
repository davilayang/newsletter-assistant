# tests/agent/test_tool_row_persistence.py
#
# Pins the shape `on_tools_executed` writes per FunctionCall/output pair.
# We don't spin up the LiveKit AgentSession — we reproduce the hook's loop
# body against mocked FunctionCall/output and assert the three resulting
# rows. The hook lives at services/agent/src/agent/agent.py inside
# AgentServer.start; if it diverges from this loop body, that's a code
# review concern (and a test failure on the next live-session probe).

import sqlite3

from dataclasses import dataclass
from pathlib import Path

import pytest

from knowledge import session_store
from knowledge.session_store import _session_tables_initialised


@dataclass
class _FakeCall:
    name: str
    arguments: str | None
    call_id: str


@dataclass
class _FakeOutput:
    output: str | None
    is_error: bool


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "sessions.db"
    _session_tables_initialised.discard(path)
    return path


def _run_hook_body(
    db: Path,
    session_id: str,
    pairs: list[tuple[_FakeCall, _FakeOutput | None]],
) -> None:
    """Mirror the on_tools_executed loop body without the AgentSession wrapper."""
    for call, output in pairs:
        result_text = output.output if output else None
        is_error = output.is_error if output else False
        call_id = getattr(call, "call_id", None)
        session_store.append_tool_call(
            session_id=session_id,
            tool_name=call.name,
            arguments=call.arguments,
            result=result_text,
            is_error=is_error,
            db_path=db,
        )
        session_store.append_turn(
            session_id,
            "tool_call",
            f"{call.name}({call.arguments[:200] if call.arguments else ''})",
            db_path=db,
            tool_call_id=call_id,
        )
        if result_text is not None:
            tool_row_content = (
                f"[TOOL ERROR]\n{result_text}" if is_error else result_text
            )
            session_store.append_turn(
                session_id,
                "tool",
                tool_row_content,
                db_path=db,
                tool_call_id=call_id,
            )


def _turns(db: Path, session_id: str) -> list[sqlite3.Row]:
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        return list(
            con.execute(
                "SELECT role, content, tool_call_id FROM turns "
                "WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        )


def test_happy_path_writes_three_rows(db: Path) -> None:
    session_store.create_session("s1", db_path=db)
    _run_hook_body(
        db,
        "s1",
        [
            (
                _FakeCall(
                    name="fetch_user_content",
                    arguments='{"url":"x"}',
                    call_id="call_abc",
                ),
                _FakeOutput(output="extracted markdown body", is_error=False),
            )
        ],
    )

    rows = _turns(db, "s1")
    assert [r["role"] for r in rows] == ["tool_call", "tool"]
    assert rows[0]["tool_call_id"] == "call_abc"
    assert rows[1]["tool_call_id"] == "call_abc"
    assert rows[1]["content"] == "extracted markdown body"

    # tool_calls audit row also written
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        audit = con.execute(
            "SELECT tool_name, result, is_error FROM tool_calls "
            "WHERE session_id = ? ORDER BY id",
            ("s1",),
        ).fetchall()
    assert len(audit) == 1
    assert audit[0]["tool_name"] == "fetch_user_content"
    assert audit[0]["result"] == "extracted markdown body"


def test_is_error_prefixes_tool_row_content(db: Path) -> None:
    session_store.create_session("s1", db_path=db)
    _run_hook_body(
        db,
        "s1",
        [
            (
                _FakeCall(name="search_knowledge", arguments="{}", call_id="call_err"),
                _FakeOutput(output="503 upstream", is_error=True),
            )
        ],
    )
    rows = _turns(db, "s1")
    tool_row = next(r for r in rows if r["role"] == "tool")
    assert tool_row["content"] == "[TOOL ERROR]\n503 upstream"


def test_none_output_skips_tool_row(db: Path) -> None:
    session_store.create_session("s1", db_path=db)
    _run_hook_body(
        db,
        "s1",
        [
            (
                _FakeCall(name="noop_tool", arguments=None, call_id="call_none"),
                _FakeOutput(output=None, is_error=False),
            )
        ],
    )
    rows = _turns(db, "s1")
    assert [r["role"] for r in rows] == ["tool_call"]
    assert rows[0]["tool_call_id"] == "call_none"
