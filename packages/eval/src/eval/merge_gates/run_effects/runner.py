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
from eval.merge_gates.run_effects.assertions.db_writes import (
    check_ended_at_populated,
    check_topic_attrs_populated_for_content,
)
from eval.merge_gates.run_effects.assertions.grounding import (
    check_relevant_to_prior_context,
    check_response_cites_sources,
)
from eval.merge_gates.run_effects.assertions.latency import (
    check_total_duration_under_ms,
    check_ttft_p90_under_ms,
)
from eval.merge_gates.run_effects.assertions.resilience import (
    check_fallback_handled_gracefully,
    check_tool_retry_count,
)
from eval.merge_gates.run_effects.assertions.tool_arg_shape import (
    check_forbid_string_booleans,
)
from eval.merge_gates.run_effects.assertions.turn_shape import (
    check_no_orphan_placeholder,
    check_no_unsolicited_recap,
)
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

        if not fixture.get("simulate_crash"):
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

    Always runs: `tool_result_non_empty`, `forbid_string_booleans`,
    `ended_at_populated`, `topic_attrs_populated_for_content`.

    Opt-in per fixture (set via YAML keys):

    - `turn_shape.no_orphan_placeholder`
    - `session_assert.ttft_p90_under_ms` / `session_assert.total_duration_under_ms`
    - `resilience.tool_retry_count` / `resilience.fallback_handled_gracefully`
    - `grounding.response_cites_sources` / `grounding.relevant_to_prior_context`
    """
    assertions: list[AssertionResult] = [
        check_tool_result_non_empty(result.captured),
        mock_coverage_assertion(
            result.captured, declared_tools=list((fixture.get("mock_tools") or {}))
        ),
    ]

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

    Three lifecycles, keyed off the name prefix. All three require that exactly the
    intended assertion failed and nothing else did — an unrelated failure alongside
    the intended one masks a regression, and is how a broken tool mock kept two
    fixtures green while the turn they existed to test never ran.

    - `selftest__` — the failure is written into the fixture on purpose, to prove
      an assertion still fires. Its `reproduces_failure` MUST fail, forever.
    - `bug__` — reproduces an open tracked bug. Its `reproduces_failure` MUST fail;
      when that assertion starts passing the bug is likely fixed, and the message
      says so rather than reading as a broken test.
    - anything else — an ordinary fixture: everything must pass.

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
    failed = {a.name for a in assertions if not a.passed}
    kind = (
        "self-test"
        if name.startswith("selftest__")
        else "bug"
        if name.startswith("bug__")
        else ""
    )

    if not kind:
        bad = [a for a in assertions if not a.passed]
        if bad:
            raise AssertionError(
                f"fixture {name!r} had {len(bad)} failed assertion(s): "
                + "; ".join(f"{a.name}: {a.detail}" for a in bad)
            )
        return

    expected = fixture.get("reproduces_failure")
    if not expected:
        raise AssertionError(
            f"{kind} fixture {name!r} has no `reproduces_failure:` key, so any "
            f"unrelated failure would satisfy it while the behaviour it names "
            f"goes unchecked."
        )
    if expected not in {a.name for a in assertions}:
        raise AssertionError(
            f"{kind} fixture {name!r} declares an assertion that did not run "
            f"({expected!r}). That is a fixture error — likely a typo or an "
            f"assertion the YAML no longer opts into — not a result about the agent."
        )

    unrelated = sorted(failed - {expected})
    if expected not in failed:
        if kind == "self-test":
            raise AssertionError(
                f"{name}: {expected} PASSED. The assertion this fixture guards has "
                f"stopped detecting its failure mode. Also failing: "
                f"{', '.join(unrelated) or 'none'}."
            )
        tracker = fixture.get("tracker", "(no tracker link in fixture)")
        raise AssertionError(
            f"{name}: the assertion this fixture reproduces ({expected}) now "
            f"PASSES — the bug it tracks may be fixed. See {tracker}. If it is, "
            f"rewrite this fixture to assert the corrected behaviour and drop "
            f"the bug__ prefix, in the same PR. Other failing assertions: "
            f"{', '.join(unrelated) or 'none'}."
        )
    if unrelated:
        raise AssertionError(
            f"{name}: {expected} failed as intended, but so did unrelated "
            f"assertion(s): {', '.join(unrelated)}. An unrelated failure can keep "
            f"this fixture green after {expected} stops failing, and usually means "
            f"the run never reached the behaviour under test."
        )
