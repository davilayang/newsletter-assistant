# tests/eval/test_replay_runner.py
# Cumulative-history contract for `eval.session_replays.run_ab`. Uses a fake
# invoke fn so the test verifies message-assembly order without touching
# any LLM provider.

from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from .test_replay_session import SESSION_ID, _seed  # reuse fixture builder


def _capture_invoke() -> tuple[Callable[..., Awaitable[str]], list[list[dict]]]:
    """Record every message list the runner passes in."""
    captured: list[list[dict]] = []

    async def _invoke(messages):
        captured.append(list(messages))
        return f"resp_{len(captured)}"

    return _invoke, captured


@pytest.fixture
def replay(tmp_path: Path):
    from eval.session_replays import SessionReplay

    sdb, rdb = _seed(tmp_path)
    return SessionReplay(SESSION_ID, sessions_db_path=sdb, corpus_db_path=rdb)


@pytest.mark.asyncio
async def test_build_messages_skips_topic_block_when_no_content_id(replay) -> None:
    from eval.session_replays import build_messages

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
    from eval.session_replays import run_ab

    invoke, captured = _capture_invoke()
    await run_ab(replay, {"A": "P"}, invoke=invoke)

    # 3 turns × 1 variant = 3 calls.
    assert len(captured) == 3
    # Each subsequent call must have strictly more messages (cumulative).
    lens = [len(c) for c in captured]
    assert lens[0] < lens[1] < lens[2]


@pytest.mark.asyncio
async def test_run_ab_applies_overrides_before_message_assembly(replay) -> None:
    """End-to-end: an override that flips every turn's intent must
    propagate into the assembled policy-message system prompt."""
    from eval.session_replays import reclassify_intent, run_ab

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
