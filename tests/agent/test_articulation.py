# tests/agent/test_articulation.py
#
# Pins the apply-coaching AgentTask module: constructed coach context,
# the coach-active guard, and outcome normalisation.

from agent.articulation import build_coach_instructions

PROFILE = {"project": "Personal Knowledge OS", "role": "Data Engineer"}
TOPIC = {"title": "DS-STAR", "core_mechanism": "iterative plan-code-verify loop"}


def test_build_coach_instructions_contains_prompt_cards_and_ask() -> None:
    text = build_coach_instructions(
        user_ask="help me apply this to my eval harness",
        profile=PROFILE,
        topic=TOPIC,
        thread_tail=["assistant: here's the summary", "user: interesting"],
    )
    assert text.startswith("You are an application coach")
    assert "Personal Knowledge OS" in text
    assert "iterative plan-code-verify loop" in text
    assert "help me apply this to my eval harness" in text
    assert "here's the summary" in text


def test_coach_active_guard_roundtrip() -> None:
    from agent.articulation import (
        clear_coach_active,
        is_coach_active,
        mark_coach_active,
    )

    assert not is_coach_active("s-guard")
    mark_coach_active("s-guard")
    assert is_coach_active("s-guard")
    clear_coach_active("s-guard")
    assert not is_coach_active("s-guard")
    assert not is_coach_active(None)


def test_normalize_outcome_coerces_bad_status_and_missing_fields() -> None:
    from agent.articulation import normalize_outcome

    assert normalize_outcome(None) == {
        "user_articulation": "",
        "target": "",
        "status": "interrupted",
    }
    out = normalize_outcome({"status": "banana", "user_articulation": "x"})
    assert out["status"] == "interrupted"
    ok = normalize_outcome(
        {"status": "deflected", "user_articulation": "", "target": "t"}
    )
    assert ok["status"] == "deflected" and ok["target"] == "t"


def test_coach_task_constructs_with_finish_tool() -> None:
    from agent.articulation import ArticulationCoachTask

    task = ArticulationCoachTask("You are an application coach. test")
    names = {getattr(t, "__name__", "") for t in task.tools}
    assert "finish_coaching" in names


class _FakeCtx:
    class session:  # noqa: N801 — shape stub
        said: list = []

        class current_agent:  # noqa: N801
            class chat_ctx:  # noqa: N801
                items: list = []

        @classmethod
        async def say(cls, text: str) -> None:
            from agent import tracing
            from agent.articulation import is_coach_active

            # codex re-review: user barge-in DURING the spoken handoff ack
            # must already attribute to the coach — flag set before say().
            cls.said.append((text, is_coach_active(tracing._session_id)))


def test_start_apply_coaching_without_content_returns_guidance(monkeypatch) -> None:
    import agent.tools.coaching as coaching

    from agent import tracing

    monkeypatch.setattr(tracing, "_session_id", "s-tool-1")
    result = _run(coaching.start_apply_coaching(_FakeCtx(), "help me apply this"))
    assert "fetch" in result.lower()


def test_start_apply_coaching_refuses_double_fire(monkeypatch) -> None:
    import agent.tools.coaching as coaching

    from agent import tracing
    from agent.articulation import clear_coach_active, mark_coach_active

    monkeypatch.setattr(tracing, "_session_id", "s-tool-2")
    mark_coach_active("s-tool-2")
    try:
        result = _run(coaching.start_apply_coaching(_FakeCtx(), "help me apply this"))
    finally:
        clear_coach_active("s-tool-2")
    assert "already" in result.lower()


def _run(coro):
    import asyncio

    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def test_start_apply_coaching_handback_writes_event_and_cooldown(
    monkeypatch, tmp_path
) -> None:
    import json as _json

    import agent.tools.coaching as coaching

    from agent import tracing
    from agent.tools._common import clear_active_content_id, set_active_content_id
    from knowledge import session_store

    sid = "s-tool-3"
    monkeypatch.setattr(tracing, "_session_id", sid)
    set_active_content_id(sid, "src::c1")
    monkeypatch.setattr(coaching, "load_profile_card", lambda: {"project": "KOS"})
    monkeypatch.setattr(coaching, "load_topic_card", lambda _cid: {"title": "T"})

    class _StubTask:
        def __init__(self, instructions: str, **kwargs) -> None:
            assert "KOS" in instructions

        def __await__(self):
            async def _done():
                return {
                    "user_articulation": "my mapping",
                    "target": "KOS",
                    "status": "done",
                }

            return _done().__await__()

    monkeypatch.setattr(coaching, "ArticulationCoachTask", _StubTask)
    events: list[dict] = []
    monkeypatch.setattr(
        session_store,
        "append_event",
        lambda s, **kw: events.append({"sid": s, **kw}) or 1,
    )
    monkeypatch.setattr(coaching, "session_store", session_store)
    coaching._LAST_HANDBACK_AT.pop(sid, None)
    try:
        result = _run(coaching.start_apply_coaching(_FakeCtx(), "help me apply this"))
        outcome = _json.loads(result)
        assert outcome == {
            "user_articulation": "my mapping",
            "target": "KOS",
            "status": "done",
        }
        assert events and events[0]["type"] == "coach_handback"
        assert events[0]["agent"] == "coach"
        # immediate refire suppressed by cooldown
        again = _run(coaching.start_apply_coaching(_FakeCtx(), "help me apply this"))
        assert "just finished" in again.lower()
    finally:
        clear_active_content_id(sid)
        coaching._LAST_HANDBACK_AT.pop(sid, None)


def test_start_apply_coaching_abnormal_end_returns_interrupted(monkeypatch) -> None:
    import json as _json

    import agent.tools.coaching as coaching

    from agent import tracing
    from agent.articulation import is_coach_active
    from agent.tools._common import clear_active_content_id, set_active_content_id
    from knowledge import session_store

    sid = "s-tool-4"
    monkeypatch.setattr(tracing, "_session_id", sid)
    set_active_content_id(sid, "src::c1")
    monkeypatch.setattr(coaching, "load_profile_card", lambda: {})
    monkeypatch.setattr(coaching, "load_topic_card", lambda _cid: {})

    class _CancelledTask:
        def __init__(self, instructions: str, **kwargs) -> None:
            ...

        def __await__(self):
            async def _boom():
                raise RuntimeError("AgentTask is cancelled")

            return _boom().__await__()

    monkeypatch.setattr(coaching, "ArticulationCoachTask", _CancelledTask)
    monkeypatch.setattr(session_store, "append_event", lambda s, **kw: 1)
    coaching._LAST_HANDBACK_AT.pop(sid, None)
    try:
        result = _run(coaching.start_apply_coaching(_FakeCtx(), "apply this"))
        assert _json.loads(result)["status"] == "interrupted"
        assert not is_coach_active(sid)
    finally:
        clear_active_content_id(sid)
        coaching._LAST_HANDBACK_AT.pop(sid, None)


def test_resolve_event_agent_immune_to_flag_clear_timing() -> None:
    """Attribution must not depend on when the coach-active flag clears
    (codex review: complete() can resolve before LiveKit drains the final
    tool's callbacks). finish_coaching rows are coach-owned by name; message
    rows are coach-owned while the session's current agent is not the main
    agent — both independent of the flag."""
    from agent.articulation import resolve_event_agent

    # flag already cleared, but the row is the coach's own finish tool
    assert resolve_event_agent("s-race", tool_name="finish_coaching") == "coach"
    # flag already cleared, but the coach task is still the current agent
    assert resolve_event_agent("s-race", current_agent_is_main=False) == "coach"
    # main agent, no flag, no coach markers
    assert resolve_event_agent("s-race", current_agent_is_main=True) is None
    assert resolve_event_agent("s-race") is None


def test_resolve_event_agent_flag_still_counts() -> None:
    from agent.articulation import (
        clear_coach_active,
        mark_coach_active,
        resolve_event_agent,
    )

    mark_coach_active("s-race-2")
    try:
        assert resolve_event_agent("s-race-2", current_agent_is_main=True) == "coach"
    finally:
        clear_coach_active("s-race-2")


def test_build_coach_tts_uses_coach_voices(monkeypatch) -> None:
    """Coach speaks with its own voice — audible mode-shift marker. Voice-only
    override; engines and fallback shape identical to the main TTS chain."""
    from agent import model_factory

    monkeypatch.setitem(
        model_factory.model_config,
        "coach_voice",
        {"kokoro": "am_michael", "openai": "onyx"},
    )
    monkeypatch.setattr(model_factory, "_local_tts_alive", lambda _url: True)
    monkeypatch.setenv("TTS_BASE_URL", "http://localhost:3000/v1")
    adapter = model_factory.build_coach_tts()
    voices = [t._opts.voice for t in adapter._tts_instances]
    assert voices == ["am_michael", "onyx"]


def test_build_coach_tts_defaults_to_main_voices_when_unconfigured(monkeypatch) -> None:
    from agent import model_factory

    monkeypatch.delitem(model_factory.model_config, "coach_voice", raising=False)
    monkeypatch.setattr(model_factory, "_local_tts_alive", lambda _url: True)
    monkeypatch.setenv("TTS_BASE_URL", "http://localhost:3000/v1")
    adapter = model_factory.build_coach_tts()
    voices = [t._opts.voice for t in adapter._tts_instances]
    assert voices == [
        model_factory.model_config["tts"]["voice"],
        model_factory.model_config["tts_fallback"]["voice"],
    ]


def test_coach_task_forwards_tts_override() -> None:
    from agent.articulation import ArticulationCoachTask

    sentinel = object()
    task = ArticulationCoachTask("You are an application coach. test", tts=sentinel)
    assert task.tts is sentinel


def test_start_apply_coaching_announces_handoff(monkeypatch) -> None:
    """Deterministic spoken marker in the MAIN voice before the coach takes
    over (pairs with the coach-voice switch)."""
    import agent.tools.coaching as coaching

    from agent import tracing
    from agent.tools._common import clear_active_content_id, set_active_content_id
    from knowledge import session_store

    sid = "s-tool-5"
    monkeypatch.setattr(tracing, "_session_id", sid)
    set_active_content_id(sid, "src::c1")
    monkeypatch.setattr(coaching, "load_profile_card", lambda: {})
    monkeypatch.setattr(coaching, "load_topic_card", lambda _cid: {})

    class _StubTask:
        def __init__(self, instructions: str, **kwargs) -> None:
            ...

        def __await__(self):
            async def _done():
                return {"user_articulation": "x", "target": "t", "status": "done"}

            return _done().__await__()

    monkeypatch.setattr(coaching, "ArticulationCoachTask", _StubTask)
    monkeypatch.setattr(session_store, "append_event", lambda s, **kw: 1)
    coaching._LAST_HANDBACK_AT.pop(sid, None)
    _FakeCtx.session.said.clear()
    try:
        _run(coaching.start_apply_coaching(_FakeCtx(), "apply this"))
        assert _FakeCtx.session.said, "no handoff announcement spoken"
        text, flag_during_say = _FakeCtx.session.said[0]
        assert "coach" in text.lower()
        assert flag_during_say, "coach flag must be active during the handoff ack"
    finally:
        clear_active_content_id(sid)
        coaching._LAST_HANDBACK_AT.pop(sid, None)
