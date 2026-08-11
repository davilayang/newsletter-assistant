"""Runner for `agent_session` fixtures.

Two modes (selected via top-level `mode:` in the fixture YAML):

- **Replay mode** (default, `mode: replay`) — the YAML authors every
  turn (user / assistant with `tool_calls` / tool). The runner replays
  them in order, dispatches each assistant `tool_calls` entry through
  `MockToolDispatcher`, captures the result, and persists
  `session_store` rows (sessions / turns / tool_calls). Fully offline;
  runs in CI without an API key.
- **LLM-driven mode** (`mode: llm`) — assistant `tool_calls` produced
  by `EVAL_MODEL` against the production tool schemas. Reuses the same
  mock dispatch + DB write paths. Skipped when `EVAL_MODEL` /
  `EVAL_API_KEY` are missing.
"""

import asyncio
import json
import sqlite3
import uuid

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import settings
from core.prompts.assembly import compose_per_turn_messages
from knowledge import session_store

from eval.merge_gates.agent_session.assertions._result import AssertionResult
from eval.merge_gates.agent_session.assertions.content import (
    CapturedToolCall,
    check_response_must_not_contain,
    check_tool_result_non_empty,
)
from eval.merge_gates.agent_session.assertions.db_writes import (
    check_ended_at_populated,
    check_topic_attrs_populated_for_content,
)
from eval.merge_gates.agent_session.assertions.grounding import (
    check_relevant_to_prior_context,
    check_response_cites_sources,
)
from eval.merge_gates.agent_session.assertions.latency import (
    check_total_duration_under_ms,
    check_ttft_p90_under_ms,
)
from eval.merge_gates.agent_session.assertions.resilience import (
    check_fallback_handled_gracefully,
    check_tool_retry_count,
)
from eval.merge_gates.agent_session.assertions.tool_arg_shape import (
    check_forbid_string_booleans,
)
from eval.merge_gates.agent_session.assertions.turn_shape import (
    check_no_orphan_placeholder,
    check_no_unsolicited_recap,
)
from eval.merge_gates.agent_session.isolation import IsolatedPaths, isolated_data_dir
from eval.merge_gates.agent_session.llm_step import LLMClient, LLMStepResponse
from eval.merge_gates.agent_session.loader import resolve_recorded_result
from eval.merge_gates.agent_session.mock_tools import (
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
    system_prompt: str | None = None,
    # Real @function_tool objects; production's LLM derives the wire
    # schema itself, so the harness never builds one.
    tool_schemas: list[Any] | None = None,
    llm_client: LLMClient | None = None,
    max_tool_hops: int = 10,
    main_agent_prompt_label: str | None = None,
    source_sessions_db: Path | None = None,
) -> RunResult:
    session_id = session_id or f"agent_session_{uuid.uuid4().hex[:8]}"
    captured: list[CapturedToolCall] = []
    mode = fixture.get("mode", "replay")
    label = main_agent_prompt_label or (
        "agent_session_replay" if mode == "replay" else "agent_session_llm"
    )

    if source_sessions_db is None:
        # Capture the production sessions.db path BEFORE isolation_data_dir
        # swaps DB_PATH onto the tmp DB. Recorded-result lookup reads from
        # the production DB; the tmp DB is empty.
        from knowledge._db import DB_PATH as _PRODUCTION_SESSIONS_DB

        source_sessions_db = _PRODUCTION_SESSIONS_DB

    def _resolver(*, tool_name: str, session_id: str, turn_ordinal: int) -> str:
        return resolve_recorded_result(
            tool_name=tool_name,
            session_id=session_id,
            turn_ordinal=turn_ordinal,
            db_path=source_sessions_db,
        )

    with isolated_data_dir(tmp_dir) as paths:
        session_store.create_session(
            session_id=session_id, main_agent_prompt_label=label
        )

        dispatcher = MockToolDispatcher(
            rules_from_yaml(fixture), recorded_result_resolver=_resolver
        )

        if mode == "llm":
            if llm_client is None:
                raise ValueError("LLM mode requires llm_client")
            if system_prompt is None:
                raise ValueError("LLM mode requires system_prompt")
            await _llm_turns(
                fixture=fixture,
                session_id=session_id,
                dispatcher=dispatcher,
                captured=captured,
                system_prompt=system_prompt,
                tool_schemas=tool_schemas or [],
                llm_client=llm_client,
                max_tool_hops=max_tool_hops,
                prompt_label=label,
            )
        else:
            await _replay_turns(
                fixture=fixture,
                session_id=session_id,
                dispatcher=dispatcher,
                captured=captured,
            )

        if not fixture.get("simulate_crash"):
            session_store.end_session(session_id, summary=f"agent_session {mode}")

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
                session_store.record_message,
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
                    arguments=json.dumps(arguments),
                    result=result,
                )

                pending_tool_call = {"name": tool_name, "result": result}

            content = turn.get("content")
            if content:
                await asyncio.to_thread(
                    session_store.record_message,
                    session_id=session_id,
                    role="assistant",
                    content=content,
                )

        elif role == "tool":
            # Tool results are sourced from the dispatcher when the
            # preceding assistant turn fired them. A bare `role: tool` row
            # in YAML is a no-op marker for replay completeness; the
            # canned content already landed via the assistant turn's
            # dispatcher call above.
            _ = pending_tool_call


async def _llm_turns(
    *,
    fixture: dict[str, Any],
    session_id: str,
    dispatcher: MockToolDispatcher,
    captured: list[CapturedToolCall],
    system_prompt: str,
    tool_schemas: list[Any],
    llm_client: LLMClient,
    max_tool_hops: int,
    prompt_label: str,
) -> None:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    # Per-turn hook injection, mirroring production's `inject_per_turn`:
    # Topic Card (only when settings.inject_topic_card) + Profile Card (only
    # when settings.inject_profile_card) appended as system messages after each
    # user turn, ephemeral (fed to the LLM, never persisted as session turns).
    # Composed once — cards are static per fixture. Calls production's
    # `compose_per_turn_messages` (Topic before Profile, empty slot dropped) so
    # the harness can't drift from the live per-turn contract. Both cards are
    # off by default (system-role cards structurally out-rank the tool-role
    # source and suppress verified retrieval — the authority-inversion finding),
    # so each fixture card is fed only when its flag is on; a fixture that needs
    # an on-path sets settings.inject_topic_card / settings.inject_profile_card,
    # same as the production unit tests.
    per_turn_msgs = compose_per_turn_messages(
        topic_card=(fixture.get("topic_card") or {})
        if settings.inject_topic_card
        else {},
        profile_card=(fixture.get("profile_card") or {})
        if settings.inject_profile_card
        else {},
    )

    for turn in fixture.get("turns", []):
        if turn.get("role") != "user":
            continue
        user_text = turn["content"]
        messages.append({"role": "user", "content": user_text})
        await asyncio.to_thread(
            session_store.record_message,
            session_id=session_id,
            role="user",
            content=user_text,
        )
        messages.extend(per_turn_msgs)

        for _ in range(max_tool_hops):
            response: LLMStepResponse = await llm_client.step(
                messages=messages, tool_schemas=tool_schemas
            )
            await asyncio.to_thread(
                session_store.append_llm_event,
                session_id=session_id,
                model_label=response.model_label,
                is_fallback=response.is_fallback,
                ttft_ms=response.ttft_ms,
                total_ms=response.total_ms,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                prompt_label=prompt_label,
            )

            if response.tool_calls:
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": response.text,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments},
                        }
                        for tc in response.tool_calls
                    ],
                }
                messages.append(assistant_msg)

                for tc in response.tool_calls:
                    try:
                        arguments = json.loads(tc.arguments) if tc.arguments else {}
                    except json.JSONDecodeError:
                        arguments = {}

                    try:
                        result_str = dispatcher.dispatch(tc.name, arguments)
                    except NoMockMatch:
                        result_str = ""

                    captured.append(
                        CapturedToolCall(
                            name=tc.name, arguments=arguments, result=result_str
                        )
                    )
                    await asyncio.to_thread(
                        session_store.append_tool_call,
                        session_id=session_id,
                        tool_name=tc.name,
                        arguments=json.dumps(arguments),
                        result=result_str,
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": result_str,
                        }
                    )
                continue

            text = response.text or ""
            messages.append({"role": "assistant", "content": text})
            await asyncio.to_thread(
                session_store.record_message,
                session_id=session_id,
                role="assistant",
                content=text,
            )
            break


def collect_assertions(
    fixture: dict[str, Any], result: RunResult
) -> list[AssertionResult]:
    """Run every assertion the fixture YAML opts into and return all results.

    Always runs: `tool_result_non_empty`, `forbid_string_booleans`,
    `ended_at_populated`, `topic_attrs_populated_for_content`.

    Opt-in per fixture (set via YAML keys):

    - `turn_shape.no_orphan_placeholder`
    - `session_assert.ttft_p90_under_ms` / `session_assert.total_duration_under_ms`
    - `resilience.tool_retry_count` / `resilience.fallback_handled_gracefully`
    - `grounding.response_cites_sources` / `grounding.relevant_to_prior_context`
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
        with sqlite3.connect(result.paths.corpus_db) as conn:
            conn.row_factory = sqlite3.Row
            assertions.append(check_topic_attrs_populated_for_content(conn, content_id))

    turn_shape_spec = fixture.get("turn_shape") or {}
    if turn_shape_spec.get("no_orphan_placeholder"):
        assistant_contents = _load_assistant_contents(
            result.paths.sessions_db, result.session_id
        )
        assertions.append(check_no_orphan_placeholder(assistant_contents))

    if turn_shape_spec.get("no_unsolicited_recap"):
        assistant_contents = _load_assistant_contents(
            result.paths.sessions_db, result.session_id
        )
        user_contents = _load_user_contents(result.paths.sessions_db, result.session_id)
        assertions.append(check_no_unsolicited_recap(user_contents, assistant_contents))

    forbidden = fixture.get("response_must_not_contain") or []
    if forbidden:
        assistant_contents = _load_assistant_contents(
            result.paths.sessions_db, result.session_id
        )
        assertions.append(
            check_response_must_not_contain(assistant_contents, forbidden)
        )

    ttft_threshold = session_spec.get("ttft_p90_under_ms")
    if ttft_threshold is not None:
        ttft_samples = _load_ttft_samples(result.paths.sessions_db, result.session_id)
        assertions.append(check_ttft_p90_under_ms(ttft_samples, float(ttft_threshold)))

    total_threshold = session_spec.get("total_duration_under_ms")
    if total_threshold is not None:
        duration = _load_session_duration_ms(
            result.paths.sessions_db, result.session_id
        )
        assertions.append(
            check_total_duration_under_ms(duration, float(total_threshold))
        )

    resilience_spec = fixture.get("resilience") or {}
    retry_spec = resilience_spec.get("tool_retry_count")
    if retry_spec:
        assertions.append(check_tool_retry_count(result.captured, retry_spec))

    if resilience_spec.get("fallback_handled_gracefully"):
        llm_events = _load_llm_events(result.paths.sessions_db, result.session_id)
        assistant_count = len(
            _load_assistant_contents(result.paths.sessions_db, result.session_id)
        )
        assertions.append(
            check_fallback_handled_gracefully(llm_events, assistant_count)
        )

    grounding_spec = fixture.get("grounding") or {}
    cites_spec = grounding_spec.get("response_cites_sources")
    if cites_spec:
        assistant_contents = _load_assistant_contents(
            result.paths.sessions_db, result.session_id
        )
        joined = "\n".join(assistant_contents)
        assertions.append(
            check_response_cites_sources(
                joined,
                cites_spec.get("expected_phrases") or [],
                int(cites_spec.get("min_hits", 1)),
            )
        )

    relevance_spec = grounding_spec.get("relevant_to_prior_context")
    if relevance_spec:
        user_contents = _load_user_contents(result.paths.sessions_db, result.session_id)
        assistant_contents = _load_assistant_contents(
            result.paths.sessions_db, result.session_id
        )
        last_user = user_contents[-1] if user_contents else ""
        last_assistant = assistant_contents[-1] if assistant_contents else ""
        assertions.append(
            check_relevant_to_prior_context(
                last_user,
                last_assistant,
                relevance_spec.get("topic_keywords") or [],
            )
        )

    return assertions


def _load_assistant_contents(sessions_db: Path, session_id: str) -> list[str]:
    with sqlite3.connect(sessions_db) as conn:
        rows = conn.execute(
            "SELECT content FROM events WHERE session_id = ? "
            "AND type = 'assistant_msg' ORDER BY seq",
            (session_id,),
        ).fetchall()
    return [r[0] for r in rows if r[0]]


def _load_user_contents(sessions_db: Path, session_id: str) -> list[str]:
    with sqlite3.connect(sessions_db) as conn:
        rows = conn.execute(
            "SELECT content FROM events WHERE session_id = ? "
            "AND type = 'user_msg' ORDER BY seq",
            (session_id,),
        ).fetchall()
    return [r[0] for r in rows if r[0]]


def _load_ttft_samples(sessions_db: Path, session_id: str) -> list[float | None]:
    with sqlite3.connect(sessions_db) as conn:
        rows = conn.execute(
            "SELECT ttft_ms FROM llm_events WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    return [r[0] for r in rows]


def _load_llm_events(sessions_db: Path, session_id: str) -> list[dict[str, Any]]:
    with sqlite3.connect(sessions_db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT model_label, is_fallback, ttft_ms FROM llm_events "
            "WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _load_session_duration_ms(sessions_db: Path, session_id: str) -> float | None:
    with sqlite3.connect(sessions_db) as conn:
        row = conn.execute(
            "SELECT started_at, ended_at FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    if row is None or row[0] is None or row[1] is None:
        return None
    from datetime import datetime

    started = datetime.fromisoformat(row[0])
    ended = datetime.fromisoformat(row[1])
    return (ended - started).total_seconds() * 1000.0
