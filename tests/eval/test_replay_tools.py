# tests/eval/test_replay_tools.py
# Tool-binding contract for `eval.replay.run_ab`. Locks the promoted-from-
# deferred `tools=[...]` runner shape: when the caller passes a tool stub
# list, `invoke` returns a `TurnResponse(text, tool_calls)` per turn and
# the runner threads tool calls back through `TurnResult.responses` for
# downstream rendering / assertion.
#
# Stub shape (per substrate README "scope deliberately narrow"): simple
# `(name, canned_result_str)` tuples. Callable-shape stubs deferred until
# a real consumer needs args-aware responses.

from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from .test_replay_session import SESSION_ID, _seed  # reuse fixture builder


@pytest.fixture
def replay(tmp_path: Path):
    from eval.replay import SessionReplay

    sdb, rdb = _seed(tmp_path)
    return SessionReplay(SESSION_ID, sessions_db_path=sdb, raw_store_db_path=rdb)


def _tool_calling_invoke(
    tool_sequence: list[tuple[str, dict]],
) -> tuple[Callable[..., Awaitable], list[list[dict]]]:
    """Fake invoke that emits a fixed tool_calls sequence + canned prose.

    The substrate doesn't know which model SDK the notebook uses, so it
    can't drive real tool selection. The contract is: notebooks adapt
    their SDK's tool-call surface into the substrate's `TurnResponse`,
    and the runner threads it through.
    """
    from eval.replay import ToolCall, TurnResponse

    captured: list[list[dict]] = []

    async def _invoke(messages):
        captured.append(list(messages))
        return TurnResponse(
            text=f"resp_{len(captured)}",
            tool_calls=[ToolCall(name=n, arguments=a) for n, a in tool_sequence],
        )

    return _invoke, captured


@pytest.mark.asyncio
async def test_run_ab_with_tools_threads_tool_calls_into_result(replay) -> None:
    """When `tools=[...]` is passed, `invoke` returns a `TurnResponse` and
    `TurnResult.responses[label]` carries the full structured response —
    text AND tool_calls — for downstream rendering / assertion."""
    from eval.replay import TurnResponse, run_ab

    invoke, _ = _tool_calling_invoke(
        [("ask_about_content", {"content_id": "abc", "question": "vitamin?"})]
    )

    result = await run_ab(
        replay,
        {"v5": "P"},
        invoke=invoke,
        tools=[("ask_about_content", "Yes, the source mentions vitamin D.")],
    )

    for turn_result in result.turns:
        response = turn_result.responses["v5"]
        assert isinstance(response, TurnResponse)
        assert response.text.startswith("resp_")
        assert len(response.tool_calls) == 1
        call = response.tool_calls[0]
        assert call.name == "ask_about_content"
        assert call.arguments["question"] == "vitamin?"


def test_recorded_tool_result_returns_session_call_output(tmp_path: Path) -> None:
    """`recorded_tool_result(replay, caller_name)` reads the production
    session's actual tool output from `core_llm_calls` so the canned
    response on a tool fire matches what the live agent saw."""
    from eval.replay import SessionReplay, recorded_tool_result
    from knowledge.session_store import append_core_llm_call

    sdb, rdb = _seed(tmp_path)
    append_core_llm_call(
        session_id=SESSION_ID,
        caller_name="ask_about_content",
        instruction=None,
        content="raw content",
        output="Yes, the source mentions vitamin D supplementation.",
        model_label="llm/test",
        timestamp="2026-06-02T10:00:00+00:00",
        db_path=sdb,
    )

    replay = SessionReplay(SESSION_ID, sessions_db_path=sdb, raw_store_db_path=rdb)
    out = recorded_tool_result(replay, "ask_about_content")
    assert out == "Yes, the source mentions vitamin D supplementation."


def test_recorded_tool_result_returns_empty_when_no_call(tmp_path: Path) -> None:
    """Pre-V032 session with no backfilled row → empty string (caller can
    fall back to a hardcoded literal). Distinguishes 'never fired' from
    'sink-write loss' via the strict_modern=False relaxation in
    `get_core_llm_call`."""
    from eval.replay import SessionReplay, recorded_tool_result

    sdb, rdb = _seed(tmp_path)
    # No append_core_llm_call — no rows for this caller.
    replay = SessionReplay(SESSION_ID, sessions_db_path=sdb, raw_store_db_path=rdb)
    out = recorded_tool_result(replay, "ask_about_content")
    assert out == ""


def test_column_html_renders_tool_calls_under_prose() -> None:
    """`column_html` accepts a `TurnResponse` and renders fired tool
    calls under the prose so side-by-side comparison shows which variant
    fired which tool."""
    from eval.replay import ToolCall, TurnResponse, column_html

    response = TurnResponse(
        text="Let me check the source.",
        tool_calls=[
            ToolCall(name="ask_about_content", arguments={"question": "vitamin?"})
        ],
    )
    html = column_html("v5", response)
    assert "Let me check the source." in html
    assert "🔧" in html
    assert "ask_about_content" in html
    assert "vitamin?" in html


def test_column_html_renders_placeholder_when_no_tool_calls() -> None:
    """When a `TurnResponse` has empty `tool_calls`, the column makes the
    absence visible (`(no tool calls)`) so a v4-vs-v5 column comparison
    shows the routing delta without ambiguity."""
    from eval.replay import TurnResponse, column_html

    response = TurnResponse(text="Just spoke, no tool fires.", tool_calls=[])
    html = column_html("v4", response)
    assert "(no tool calls)" in html


def test_column_html_string_input_unchanged_back_compat() -> None:
    """Existing notebooks that pass `str` (prose-only legacy contract)
    must not see tool-call decorations — keeps the column shape stable
    across the substrate upgrade."""
    from eval.replay import column_html

    html = column_html("v4", "Some prose.")
    assert "Some prose." in html
    assert "🔧" not in html
    assert "(no tool calls)" not in html


@pytest.mark.asyncio
async def test_run_ab_without_tools_keeps_str_return_back_compat(replay) -> None:
    """Default path (`tools=()` / unset) must keep the existing str
    contract — old notebooks pass an `InvokeFn -> str` and read
    `TurnResult.responses[label]` as a string. Promotion of the
    deferred kwarg must not break existing consumers."""
    from eval.replay import run_ab

    captured: list[list[dict]] = []

    async def _str_invoke(messages):
        captured.append(list(messages))
        return f"resp_{len(captured)}"

    result = await run_ab(replay, {"v4": "P"}, invoke=_str_invoke)

    for turn_result in result.turns:
        response = turn_result.responses["v4"]
        assert isinstance(response, str)
        assert response.startswith("resp_")
