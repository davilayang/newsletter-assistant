"""Deterministic replay runner for `agent_session` fixtures.

PR C scope: the YAML authors every turn (user / assistant with
`tool_calls` / tool). The runner replays them in order, dispatches each
assistant `tool_calls` entry through `MockToolDispatcher`, captures the
result, and persists `session_store` rows (sessions / turns /
tool_calls).

PR D will layer a real LLM-driven mode (assistant tool_calls produced by
`gpt-4.1-mini` against the production tool schemas), reusing the same
mock dispatch + DB write paths. The integration contract stays stable.
"""

import asyncio
import json
import sqlite3
import uuid

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from knowledge import session_store

from eval.agent_session.assertions._result import AssertionResult
from eval.agent_session.assertions.content import (
    CapturedToolCall,
    check_tool_result_non_empty,
)
from eval.agent_session.assertions.db_writes import (
    check_ended_at_populated,
    check_topic_attrs_populated_for_content,
)
from eval.agent_session.assertions.tool_arg_shape import (
    check_forbid_string_booleans,
)
from eval.agent_session.isolation import IsolatedPaths, isolated_data_dir
from eval.agent_session.mock_tools import (
    MockToolDispatcher,
    NoMockMatch,
    rules_from_yaml,
)


@dataclass
class RunResult:
    session_id: str
    captured: list[CapturedToolCall]
    paths: IsolatedPaths
    fixture_name: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


async def run_fixture(
    fixture: dict[str, Any],
    *,
    tmp_dir: Path,
    session_id: str | None = None,
) -> RunResult:
    session_id = session_id or f"agent_session_{uuid.uuid4().hex[:8]}"
    captured: list[CapturedToolCall] = []

    with isolated_data_dir(tmp_dir) as paths:
        session_store.create_session(
            session_id=session_id,
            main_agent_prompt_label="agent_session_replay",
        )

        dispatcher = MockToolDispatcher(rules_from_yaml(fixture))
        await _replay_turns(
            fixture=fixture,
            session_id=session_id,
            dispatcher=dispatcher,
            captured=captured,
        )

        session_store.end_session(session_id, summary="agent_session replay")

        return RunResult(
            session_id=session_id,
            captured=captured,
            paths=paths,
            fixture_name=fixture.get("name", ""),
        )


async def _replay_turns(
    *,
    fixture: dict[str, Any],
    session_id: str,
    dispatcher: MockToolDispatcher,
    captured: list[CapturedToolCall],
) -> None:
    pending_tool_call: dict[str, Any] | None = None

    for turn in fixture.get("turns", []):
        role = turn["role"]

        if role == "user":
            await asyncio.to_thread(
                session_store.append_turn,
                session_id=session_id,
                role="user",
                content=turn["content"],
            )

        elif role == "assistant":
            tool_calls = turn.get("tool_calls") or []
            for tc in tool_calls:
                tool_name = tc["name"]
                arguments_raw = tc.get("arguments", "{}")
                try:
                    arguments = (
                        arguments_raw
                        if isinstance(arguments_raw, dict)
                        else json.loads(arguments_raw)
                    )
                except json.JSONDecodeError:
                    arguments = {}

                try:
                    result = dispatcher.dispatch(tool_name, arguments)
                except NoMockMatch:
                    result = ""

                captured.append(
                    CapturedToolCall(name=tool_name, arguments=arguments, result=result)
                )

                await asyncio.to_thread(
                    session_store.append_tool_call,
                    session_id=session_id,
                    tool_name=tool_name,
                    arguments=(
                        arguments_raw
                        if isinstance(arguments_raw, str)
                        else json.dumps(arguments_raw)
                    ),
                    result=result,
                )

                pending_tool_call = {"name": tool_name, "result": result}

            content = turn.get("content")
            if content:
                await asyncio.to_thread(
                    session_store.append_turn,
                    session_id=session_id,
                    role="assistant",
                    content=content,
                )

        elif role == "tool":
            # PR C: tool results are sourced from the dispatcher when the
            # preceding assistant turn fired them. A bare `role: tool` row
            # in YAML is a no-op marker for replay completeness; the
            # canned content already landed via the assistant turn's
            # dispatcher call above.
            _ = pending_tool_call


def collect_assertions(
    fixture: dict[str, Any], result: RunResult
) -> list[AssertionResult]:
    """Run every assertion the fixture YAML opts into and return all results.

    PR C surface: `tool_result_non_empty` (always), `forbid_string_booleans`
    (`tool_argument_shape:` block), `ended_at_populated`
    (`session_assert.ended_at_populated`), `topic_attrs_populated_for_content`
    (`db_assert.topic_attrs_populated_for_content:`).
    """
    assertions: list[AssertionResult] = [check_tool_result_non_empty(result.captured)]

    tool_arg_spec = fixture.get("tool_argument_shape") or {}
    if tool_arg_spec:
        assertions.append(check_forbid_string_booleans(result.captured, tool_arg_spec))

    session_spec = fixture.get("session_assert") or {}
    if session_spec.get("ended_at_populated"):
        with sqlite3.connect(result.paths.sessions_db) as conn:
            conn.row_factory = sqlite3.Row
            assertions.append(check_ended_at_populated(conn, result.session_id))

    db_spec = fixture.get("db_assert") or {}
    content_id = db_spec.get("topic_attrs_populated_for_content")
    if content_id:
        with sqlite3.connect(result.paths.raw_store_db) as conn:
            conn.row_factory = sqlite3.Row
            assertions.append(check_topic_attrs_populated_for_content(conn, content_id))

    return assertions
