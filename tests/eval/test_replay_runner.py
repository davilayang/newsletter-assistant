# tests/eval/test_replay_runner.py
# Cumulative-history contract for `eval.replay.run_ab`. Uses a fake
# invoke fn so the test verifies message-assembly order without touching
# any LLM provider.

from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from .test_replay_session import SESSION_ID, _seed  # reuse fixture builder


async def _echo_invoke(messages):
    """Return a deterministic summary of the input messages so tests can
    assert on what the runner assembled."""
    roles = [m["role"] for m in messages]
    last_user = next(
        (m["content"] for m in reversed(messages) if m["role"] == "user"),
        "",
    )
    return f"roles={','.join(roles)}|last_user={last_user}"


def _capture_invoke() -> tuple[Callable[..., Awaitable[str]], list[list[dict]]]:
    """Record every message list the runner passes in."""
    captured: list[list[dict]] = []

    async def _invoke(messages):
        captured.append(list(messages))
        return f"resp_{len(captured)}"

    return _invoke, captured


@pytest.fixture
def replay(tmp_path: Path):
    from eval.replay import SessionReplay

    sdb, rdb = _seed(tmp_path)
    return SessionReplay(SESSION_ID, sessions_db_path=sdb, raw_store_db_path=rdb)


@pytest.mark.asyncio
async def test_run_ab_returns_one_turn_result_per_user_turn(replay) -> None:
    from eval.replay import run_ab

    result = await run_ab(replay, {"A": "PA"}, invoke=_echo_invoke)
    assert result.session_id == SESSION_ID
    assert result.variants == ["A"]
    assert [t.user_text for t in result.turns] == [
        "first question",
        "second question",
        "third question",
    ]


@pytest.mark.asyncio
async def test_run_ab_fans_out_all_variants_per_turn(replay) -> None:
    from eval.replay import run_ab

    result = await run_ab(
        replay,
        {"A": "system_A", "B": "system_B"},
        invoke=_echo_invoke,
    )
    assert result.variants == ["A", "B"]
    for tr in result.turns:
        assert set(tr.responses.keys()) == {"A", "B"}


@pytest.mark.asyncio
async def test_run_ab_limit_caps_turns(replay) -> None:
    from eval.replay import run_ab

    result = await run_ab(replay, {"A": "PA"}, invoke=_echo_invoke, limit=2)
    assert len(result.turns) == 2


@pytest.mark.asyncio
async def test_run_ab_empty_prompts_raises(replay) -> None:
    from eval.replay import run_ab

    with pytest.raises(ValueError):
        await run_ab(replay, {}, invoke=_echo_invoke)


@pytest.mark.asyncio
async def test_build_messages_first_turn_has_no_history(replay) -> None:
    from eval.replay import build_messages

    turns = replay.turns()
    msgs = build_messages("PROMPT_A", turns, 0)

    # leading system prompt + (user, topic-sys, profile-sys, policy-sys)
    assert msgs[0] == {"role": "system", "content": "PROMPT_A"}
    assert msgs[1]["role"] == "user"
    assert msgs[1]["content"] == "first question"
    assert "Topic card:" in msgs[2]["content"]
    assert msgs[2]["role"] == "system"
    assert "User profile:" in msgs[3]["content"]
    assert "Shape this turn as: reduce" in msgs[4]["content"]
    # No assistant entries on the first turn — the LLM is asked to produce it
    assert not any(m["role"] == "assistant" for m in msgs)


@pytest.mark.asyncio
async def test_build_messages_later_turn_includes_recorded_history(replay) -> None:
    from eval.replay import build_messages

    turns = replay.turns()
    msgs = build_messages("PROMPT_A", turns, 2)

    # Two prior turns → two recorded assistant entries before the current user turn.
    assistant_msgs = [m for m in msgs if m["role"] == "assistant"]
    assert len(assistant_msgs) == 2
    assert assistant_msgs[0]["content"].startswith("first answer part 1")
    assert assistant_msgs[1]["content"] == "second answer"

    # Final user message is the current turn (not historical).
    last_user_indices = [i for i, m in enumerate(msgs) if m["role"] == "user"]
    assert msgs[last_user_indices[-1]]["content"] == "third question"


@pytest.mark.asyncio
async def test_build_messages_skips_topic_block_when_no_content_id(replay) -> None:
    from eval.replay import build_messages

    turns = replay.turns()
    # Turn 1 (ordinal 1) has topic_content_id=None.
    msgs = build_messages("P", turns, 1)
    # The "current turn" block (last 3-4 system msgs after history) should
    # NOT contain "Topic card:".
    # History tail is up to (and including) current turn's user msg + sys stack.
    last_user_idx = max(i for i, m in enumerate(msgs) if m["role"] == "user")
    tail = msgs[last_user_idx:]
    assert not any("Topic card:" in m["content"] for m in tail if m["role"] == "system")


@pytest.mark.asyncio
async def test_run_ab_invoke_receives_cumulative_history(replay) -> None:
    from eval.replay import run_ab

    invoke, captured = _capture_invoke()
    await run_ab(replay, {"A": "P"}, invoke=invoke)

    # 3 turns × 1 variant = 3 calls.
    assert len(captured) == 3
    # Each subsequent call must have strictly more messages (cumulative).
    lens = [len(c) for c in captured]
    assert lens[0] < lens[1] < lens[2]


@pytest.mark.asyncio
async def test_run_ab_records_recorded_response_on_each_turn(replay) -> None:
    from eval.replay import run_ab

    result = await run_ab(replay, {"A": "P"}, invoke=_echo_invoke)
    assert result.turns[0].recorded_response.startswith("first answer part 1")
    assert result.turns[1].recorded_response == "second answer"
    assert result.turns[2].recorded_response == "third answer"


@pytest.mark.asyncio
async def test_run_ab_applies_overrides_before_message_assembly(replay) -> None:
    """End-to-end: an override that flips every turn's intent must
    propagate into the assembled policy-message system prompt."""
    from eval.replay import reclassify_intent, run_ab

    invoke, captured = _capture_invoke()
    await run_ab(
        replay,
        {"A": "P"},
        invoke=invoke,
        overrides=(reclassify_intent(lambda t: True, "applicability"),),
    )
    # Every assembled call should contain the new policy directive ("apply").
    for messages in captured:
        policy_msgs = [
            m for m in messages if "Shape this turn as: apply" in m["content"]
        ]
        assert policy_msgs, "override didn't reach the assembled message stack"
