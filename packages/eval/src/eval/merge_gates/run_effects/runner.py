"""Runner for `run_effects` fixtures.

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

from knowledge import session_store

from eval.merge_gates.run_effects.assertions._result import AssertionResult
from eval.merge_gates.run_effects.assertions.content import (
    CapturedToolCall,
    check_response_must_not_contain,
    check_tool_result_non_empty,
)
from eval.merge_gates.run_effects.assertions.latency import check_ttft_p90_under_ms
from eval.merge_gates.run_effects.assertions.resilience import check_tool_retry_count
from eval.merge_gates.run_effects.isolation import IsolatedPaths, isolated_data_dir
from eval.merge_gates.run_effects.llm_step import LLMClient, LLMStepResponse
from eval.merge_gates.run_effects.loader import resolve_recorded_result
from eval.merge_gates.run_effects.mock_tools import (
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
    session_id = session_id or f"run_effects_{uuid.uuid4().hex[:8]}"
    captured: list[CapturedToolCall] = []
    mode = fixture.get("mode", "replay")
    label = main_agent_prompt_label or (
        "run_effects_replay" if mode == "replay" else "run_effects_llm"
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

        session_store.end_session(session_id, summary=f"run_effects {mode}")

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
                    mock_miss = False
                except NoMockMatch:
                    result = NO_MOCK_SENTINEL
                    mock_miss = True

                captured.append(
                    CapturedToolCall(
                        name=tool_name,
                        arguments=arguments,
                        result=result,
                        mock_miss=mock_miss,
                    )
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
                        mock_miss = False
                    except NoMockMatch:
                        result_str = NO_MOCK_SENTINEL
                        mock_miss = True

                    captured.append(
                        CapturedToolCall(
                            name=tc.name,
                            arguments=arguments,
                            result=result_str,
                            mock_miss=mock_miss,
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

    Always runs: `tool_result_non_empty`, `all_tool_calls_mocked`.

    No assertion here covers a DB row the *agent* wrote: this gate mocks at
    the tool boundary, so tool bodies never execute and never write. That
    coverage belongs in unit tests calling the tool path directly, e.g.
    `tests/agent/test_extract_content_topic_card.py`, which patches only
    `core.llm` and asserts real `topic_attrs` rows land in a tmp SQLite.

    Opt-in per fixture (set via YAML keys):

    - `session_assert.ttft_p90_under_ms`
    - `resilience.tool_retry_count`
    """
    assertions: list[AssertionResult] = [
        check_tool_result_non_empty(result.captured),
        mock_coverage_assertion(
            result.captured, declared_tools=list((fixture.get("mock_tools") or {}))
        ),
    ]

    session_spec = fixture.get("session_assert") or {}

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

    resilience_spec = fixture.get("resilience") or {}
    retry_spec = resilience_spec.get("tool_retry_count")
    if retry_spec:
        assertions.append(check_tool_retry_count(result.captured, retry_spec))

    return assertions


def _load_assistant_contents(sessions_db: Path, session_id: str) -> list[str]:
    with sqlite3.connect(sessions_db) as conn:
        rows = conn.execute(
            "SELECT content FROM events WHERE session_id = ? "
            "AND type = 'assistant_msg' ORDER BY seq",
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


# Name of the always-on assertion reporting that every tool call the agent made had
# a mock rule. Shared so the runner and the verdict check cannot drift apart.
MOCK_COVERAGE = "all_tool_calls_mocked"

# Handed to the agent when a call has no mock rule. Deliberately conspicuous: an
# empty string reads as a tool that legitimately returned nothing, and the agent's
# reply to THAT can look perfectly reasonable — which is how four fixtures spent two
# months "reproducing" bugs against content they had never been given.
NO_MOCK_SENTINEL = "[HARNESS] NO MOCK DEFINED for this tool call"


def mock_coverage_assertion(
    captured: list[CapturedToolCall], declared_tools: list[str] | None = None
) -> AssertionResult:
    """Did every tool call the agent made have a mock rule in the fixture?

    Always runs. A miss means the run did not exercise the fixture's scenario, so it
    is reported as a named failure rather than left as an empty tool result that is
    indistinguishable from a deliberate one (`result: ""`).
    """
    misses = [c for c in captured if c.mock_miss]
    # Zero calls passes vacuously on its own terms, so a fixture that wrote mock
    # rules and never reached them is reported too: the scenario never started.
    if not misses and declared_tools and not captured:
        return AssertionResult(
            passed=False,
            name=MOCK_COVERAGE,
            detail=(
                f"fixture declares mocks for {', '.join(sorted(declared_tools))} "
                f"but the agent called no tools at all"
            ),
        )
    if not misses:
        return AssertionResult(
            passed=True,
            name=MOCK_COVERAGE,
            detail=f"all {len(captured)} tool call(s) matched a mock rule",
        )
    detail = "; ".join(f"no mock for {c.name}({c.arguments!r})" for c in misses)
    return AssertionResult(passed=False, name=MOCK_COVERAGE, detail=detail)


def check_expectations(
    fixture: dict[str, Any], assertions: list[AssertionResult]
) -> None:
    """Raise unless the fixture's assertions came out the way its lifecycle demands.

    Every assertion the fixture opted into must pass, and the run must have mocked
    every tool the agent called — a mock miss means the run never reached the
    behaviour the fixture describes, and is how a broken tool mock once kept two
    fixtures green while the turn they existed to test never ran.

    The `selftest__` and `bug__` expect-failure lifecycles were removed on
    2026-09-12 with their last fixtures. `selftest__tool_retry_count` duplicated
    `test_run_effects_resilience.py::test_tool_retry_count_red_when_above_max`
    exactly — same tool, same bounds, same three calls — and
    `bug__not_found_no_recovery` guarded a defect `turn_decisions`' drill-down
    probes already cover. Both reasons generalise: proving a checker fires is a
    unit test's job, and reproducing an open bug belongs on the surface that
    guards the rule. Recover from git history if a case arises that neither
    covers.

    Raises rather than asserting, so the contract survives `python -O`.
    """
    name = fixture["name"]

    # A mock miss ends the verdict on its own, before any lifecycle rule runs. An
    # expecting-failure fixture is SATISFIED by a failing assertion, so without this
    # the miss could be the very failure that makes such a fixture pass — moving the
    # silent failure rather than removing it.
    missed = [a for a in assertions if a.name == MOCK_COVERAGE and not a.passed]
    if missed:
        raise AssertionError(
            f"{name}: {missed[0].detail}. The agent called a tool this fixture does "
            f"not mock, so the run did not exercise what the fixture describes. Add "
            f'a rule for it (declare a deliberate empty with `result: ""`).'
        )

    if not assertions:
        raise AssertionError(
            f"fixture {name!r} ran no assertions — a fixture that checks nothing "
            f"passes vacuously."
        )
    bad = [a for a in assertions if not a.passed]
    if bad:
        raise AssertionError(
            f"fixture {name!r} had {len(bad)} failed assertion(s): "
            + "; ".join(f"{a.name}: {a.detail}" for a in bad)
        )
