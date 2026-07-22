# tests/eval/test_replay_tools.py
# Tool-binding contract for `eval.session_replays.run_ab`. Locks the promoted-from-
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
    from eval.session_replays import SessionReplay

    sdb, rdb = _seed(tmp_path)
    return SessionReplay(SESSION_ID, sessions_db_path=sdb, corpus_db_path=rdb)


def _tool_calling_invoke(
    tool_sequence: list[tuple[str, dict]],
) -> tuple[Callable[..., Awaitable], list[list[dict]]]:
    """Fake invoke that emits a fixed tool_calls sequence + canned prose.

    The substrate doesn't know which model SDK the notebook uses, so it
    can't drive real tool selection. The contract is: notebooks adapt
    their SDK's tool-call surface into the substrate's `TurnResponse`,
    and the runner threads it through.
    """
    from eval.session_replays import ToolCall, TurnResponse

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
    from eval.session_replays import TurnResponse, run_ab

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


def test_turns_survives_missing_policy_log(tmp_path: Path) -> None:
    """Post-0.31.0 (CHANGELOG: `policy_log` frozen 2026-06-01), production
    sessions have zero `policy_log` rows. `SessionReplay.turns()` must
    walk user turns from `turns` directly, synthesise a default policy,
    and derive `topic_content_id` from the most recent fetch tool_call's
    args (mirrors production's `set_active_content_id` write path).
    Without this, every post-0.31.0 prod session loads as zero turns and
    the substrate is unusable.
    """
    import sqlite3

    from datetime import datetime, timedelta, timezone

    from eval.session_replays import SessionReplay

    from .test_replay_session import _CREATE_CORPUS_DB, _CREATE_SESSIONS_DB

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "corpus.db"
    session_id = "post-0.31.0-no-policy-log"
    started = "2026-06-15T19:47:56+00:00"

    with sqlite3.connect(sdb) as con:
        con.executescript(_CREATE_SESSIONS_DB)
        con.execute(
            "INSERT INTO sessions (session_id, started_at, summary, "
            "main_agent_prompt_label) VALUES (?, ?, ?, ?)",
            (session_id, started, "post-freeze session", "v4"),
        )
        ts = datetime(2026, 6, 15, 19, 47, 56, tzinfo=timezone.utc)
        plan = [
            ("user", "fetch latest from kp queue"),
            ("tool_call", 'fetch_subscription({"source":"kp_queue"})'),
            ("tool", "Latest 10 kp_queue items..."),
            ("assistant", "Here are the latest items..."),
            ("user", "first item"),
            (
                "tool_call",
                'fetch_subscription_item({"content_id":"kp_queue::scishow-supplements"})',
            ),
            ("tool", "# SciShow Explores Effectiveness of Popular Supplements..."),
            ("assistant", "The next piece explores omega-3 supplements..."),
            ("user", "how about vitamin?"),
            ("assistant", "The content doesn't mention vitamins."),
        ]
        last_tc_id = None
        for i, (role, content) in enumerate(plan):
            stamp = (ts + timedelta(seconds=i)).isoformat()
            if role == "tool_call":
                name, args = content.split("(", 1)
                last_tc_id = con.execute(
                    "INSERT INTO tool_calls (session_id, tool_name, arguments, "
                    "result, timestamp) VALUES (?, ?, ?, NULL, ?) RETURNING id",
                    (session_id, name, args.rstrip(")"), stamp),
                ).fetchone()[0]
                con.execute(
                    "INSERT INTO events (session_id, seq, timestamp, type, "
                    "tool_call_ref) VALUES (?, ?, ?, 'tool_call', ?)",
                    (session_id, i + 1, stamp, last_tc_id),
                )
            elif role == "tool":
                con.execute(
                    "UPDATE tool_calls SET result = ? WHERE id = ?",
                    (content, last_tc_id),
                )
                con.execute(
                    "INSERT INTO events (session_id, seq, timestamp, type, "
                    "tool_call_ref) VALUES (?, ?, ?, 'tool_result', ?)",
                    (session_id, i + 1, stamp, last_tc_id),
                )
            else:
                con.execute(
                    "INSERT INTO events (session_id, seq, timestamp, type, content) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (session_id, i + 1, stamp, f"{role}_msg", content),
                )
        # No policy_log rows — production stopped writing them on 0.31.0.

    with sqlite3.connect(rdb) as con:
        con.executescript(_CREATE_CORPUS_DB)
        con.execute(
            "INSERT INTO topic_attrs (content_id, attribute, value, generated_at, "
            "generator_version, valid_from) VALUES (?, ?, ?, ?, ?, ?)",
            (
                "kp_queue::scishow-supplements",
                "core_mechanism",
                "Omega-3 efficacy on cardiovascular health.",
                started,
                "kp_v1",
                started,
            ),
        )

    replay = SessionReplay(session_id, sessions_db_path=sdb, corpus_db_path=rdb)
    turns = replay.turns()

    # Three user turns walked from `turns` table without any policy_log join.
    assert len(turns) == 3
    user_texts = [t.user_text for t in turns]
    assert user_texts == [
        "fetch latest from kp queue",
        "first item",
        "how about vitamin?",
    ]

    # Topic content_id derived from the most recent preceding tool_call's
    # args. Turns 0 & 1 precede the SciShow drilldown — no Topic Card.
    # Turn 2 ("how about vitamin?") follows the kp_queue fetch_subscription_item
    # — Topic Card for `kp_queue::scishow-supplements` lands.
    assert turns[0].topic_content_id is None
    assert turns[1].topic_content_id is None
    assert turns[2].topic_content_id == "kp_queue::scishow-supplements"
    assert turns[2].topic_card == {
        "core_mechanism": "Omega-3 efficacy on cardiovascular health.",
    }

    # Default policy synthesised (no policy_log row to read from).
    for turn in turns:
        assert turn.policy is not None
        assert turn.intent is None  # no classifier rows post-0.31.0


def test_recorded_tool_result_returns_session_call_output(tmp_path: Path) -> None:
    """`recorded_tool_result(replay, caller_name)` reads the production
    session's actual tool output from `core_llm_calls` so the canned
    response on a tool fire matches what the live agent saw."""
    from eval.session_replays import SessionReplay, recorded_tool_result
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

    replay = SessionReplay(SESSION_ID, sessions_db_path=sdb, corpus_db_path=rdb)
    out = recorded_tool_result(replay, "ask_about_content")
    assert out == "Yes, the source mentions vitamin D supplementation."


def test_recorded_tool_result_returns_empty_when_no_call(tmp_path: Path) -> None:
    """Pre-V032 session with no backfilled row → empty string (caller can
    fall back to a hardcoded literal). Distinguishes 'never fired' from
    'sink-write loss' via the strict_modern=False relaxation in
    `get_core_llm_call`."""
    from eval.session_replays import SessionReplay, recorded_tool_result

    sdb, rdb = _seed(tmp_path)
    # No append_core_llm_call — no rows for this caller.
    replay = SessionReplay(SESSION_ID, sessions_db_path=sdb, corpus_db_path=rdb)
    out = recorded_tool_result(replay, "ask_about_content")
    assert out == ""


def test_column_html_renders_tool_calls_under_prose() -> None:
    """`column_html` accepts a `TurnResponse` and renders fired tool
    calls under the prose so side-by-side comparison shows which variant
    fired which tool."""
    from eval.session_replays import ToolCall, TurnResponse, column_html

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
    from eval.session_replays import TurnResponse, column_html

    response = TurnResponse(text="Just spoke, no tool fires.", tool_calls=[])
    html = column_html("v4", response)
    assert "(no tool calls)" in html


def test_column_html_string_input_unchanged_back_compat() -> None:
    """Existing notebooks that pass `str` (prose-only legacy contract)
    must not see tool-call decorations — keeps the column shape stable
    across the substrate upgrade."""
    from eval.session_replays import column_html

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
    from eval.session_replays import run_ab

    captured: list[list[dict]] = []

    async def _str_invoke(messages):
        captured.append(list(messages))
        return f"resp_{len(captured)}"

    result = await run_ab(replay, {"v4": "P"}, invoke=_str_invoke)

    for turn_result in result.turns:
        response = turn_result.responses["v4"]
        assert isinstance(response, str)
        assert response.startswith("resp_")
