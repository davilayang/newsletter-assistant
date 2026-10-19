# tests/eval/test_replay_production_messages.py
#
# Pins SessionReplay.production_messages(): the message list production's
# main-agent ChatContext held when a recorded user turn reached the LLM,
# just before a recorded assistant event was generated, in the fixture shape `eval._shared.prod_chat_ctx.build_chat_ctx` accepts.

from pathlib import Path

import pytest

from eval.session_replays.session import SessionReplay
from knowledge.session_store import (
    _session_tables_initialised,
    create_session,
    get_events,
    record_message,
    record_tool_call,
)


@pytest.fixture()
def dbs(tmp_path: Path) -> tuple[Path, Path]:
    sessions_db = tmp_path / "sessions.db"
    _session_tables_initialised.discard(sessions_db)
    return sessions_db, tmp_path / "corpus.db"


def test_history_carries_the_tool_call_and_its_result(dbs) -> None:
    sessions_db, corpus_db = dbs
    create_session("s1", db_path=sessions_db)
    record_message("s1", "user", "tell me the first item", db_path=sessions_db)
    record_message("s1", "assistant", "Fetching now.", db_path=sessions_db)
    record_tool_call(
        "s1",
        tool_name="fetch_subscription_item",
        arguments='{"content_id": "kp::1"}',
        result="extraction narrative",
        provider_call_id="call_1",
        db_path=sessions_db,
    )
    record_message("s1", "assistant", "The first item is X.", db_path=sessions_db)
    record_message("s1", "user", "what problems does it name?", db_path=sessions_db)
    record_message("s1", "assistant", "The answer to reproduce.", db_path=sessions_db)
    replay = SessionReplay("s1", sessions_db_path=sessions_db, corpus_db_path=corpus_db)
    answer = next(
        e
        for e in get_events("s1", db_path=sessions_db)
        if e.content == "The answer to reproduce."
    )

    messages = replay.production_messages("PROMPT", before_seq=answer.seq)

    assert messages[0] == {"role": "system", "content": "PROMPT"}
    assert messages[1]["role"] == "assistant"
    assert messages[1]["content"].startswith("Current date and time:")
    assert messages[2:] == [
        {"role": "user", "content": "tell me the first item"},
        # A tool's own `session.say()` filler lands as a separate message;
        # production's context keeps the call on an assistant item of its own.
        {"role": "assistant", "content": "Fetching now."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "fetch_subscription_item",
                        "arguments": '{"content_id": "kp::1"}',
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "extraction narrative"},
        {"role": "assistant", "content": "The first item is X."},
        {"role": "user", "content": "what problems does it name?"},
    ]


def _call(name: str, call_id: str) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": "{}"},
    }


def test_parallel_batch_shares_one_assistant_and_sequential_calls_do_not(
    dbs,
) -> None:
    sessions_db, corpus_db = dbs
    create_session("s2", db_path=sessions_db)
    record_message("s2", "user", "compare them", db_path=sessions_db)
    for cid in ("a", "b"):
        record_tool_call(
            "s2",
            tool_name="recall",
            arguments="{}",
            result=f"out {cid}",
            provider_call_id=cid,
            group_id="g1",
            db_path=sessions_db,
        )
    record_tool_call(
        "s2",
        tool_name="ask_about_content",
        arguments="{}",
        result="boom",
        is_error=True,
        provider_call_id="c",
        db_path=sessions_db,
    )
    record_message("s2", "assistant", "answer", db_path=sessions_db)
    answer = get_events("s2", db_path=sessions_db)[-1]

    messages = SessionReplay(
        "s2", sessions_db_path=sessions_db, corpus_db_path=corpus_db
    ).production_messages("P", before_seq=answer.seq)

    assert messages[3:] == [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call("recall", "a"), _call("recall", "b")],
        },
        {"role": "tool", "tool_call_id": "a", "content": "out a"},
        {"role": "tool", "tool_call_id": "b", "content": "out b"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call("ask_about_content", "c")],
        },
        {"role": "tool", "tool_call_id": "c", "content": "boom", "is_error": True},
    ]


def test_coach_events_are_left_out(dbs) -> None:
    sessions_db, corpus_db = dbs
    create_session("s3", db_path=sessions_db)
    record_message("s3", "user", "coach me", db_path=sessions_db)
    record_message("s3", "assistant", "coach line", agent="coach", db_path=sessions_db)
    record_message("s3", "user", "back to the piece", db_path=sessions_db)
    record_message("s3", "assistant", "answer", db_path=sessions_db)
    answer = get_events("s3", db_path=sessions_db)[-1]

    messages = SessionReplay(
        "s3", sessions_db_path=sessions_db, corpus_db_path=corpus_db
    ).production_messages("P", before_seq=answer.seq)

    assert [m["content"] for m in messages[2:]] == ["coach me", "back to the piece"]


def test_a_tools_own_filler_follows_its_call(dbs) -> None:
    # The tool speaks its filler while it runs, but `events` records the call
    # only when it finishes, so the filler is logged first. Production's
    # context inserted the call when the model generated it.
    sessions_db, corpus_db = dbs
    create_session("s4", db_path=sessions_db)
    record_message("s4", "user", "what else?", db_path=sessions_db)
    record_message(
        "s4", "assistant", "Let me look that up in the content.", db_path=sessions_db
    )
    record_tool_call(
        "s4",
        tool_name="ask_about_content",
        arguments="{}",
        result="source says",
        provider_call_id="c1",
        db_path=sessions_db,
    )
    record_message("s4", "assistant", "answer", db_path=sessions_db)
    answer = get_events("s4", db_path=sessions_db)[-1]

    messages = SessionReplay(
        "s4", sessions_db_path=sessions_db, corpus_db_path=corpus_db
    ).production_messages("P", before_seq=answer.seq)

    assert messages[3:] == [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call("ask_about_content", "c1")],
        },
        {"role": "assistant", "content": "Let me look that up in the content."},
        {"role": "tool", "tool_call_id": "c1", "content": "source says"},
    ]


def test_filler_table_matches_what_the_tools_say() -> None:
    # Coaching's handoff line is excluded: coach events are skipped anyway.
    import re

    from eval.session_replays.session import _TOOL_FILLERS

    tools_dir = Path(__file__).parents[2] / "services/agent/src/agent/tools"
    said = {
        m.group(1)
        for f in tools_dir.glob("*.py")
        if f.name != "coaching.py"
        for m in re.finditer(r'session\.say\(\s*f?"([^"]+)"', f.read_text())
    }
    prefixes = [p for ps in _TOOL_FILLERS.values() for p in ps]
    assert all(any(s.startswith(p) for p in prefixes) for s in said), said
    assert all(any(s.startswith(p) for s in said) for p in prefixes), prefixes
