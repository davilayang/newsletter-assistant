"""Verify AgentSession is constructed with the turn-detection wiring required
by the 2026-05-19 voice-turn-detection-fix plan. Guards against a future
refactor silently dropping the params and reintroducing the fragmentation bug.
"""

from livekit.plugins.turn_detector.multilingual import MultilingualModel  # noqa: F401


def test_agent_session_turn_detection_wired() -> None:
    from agent import agent as agent_module

    src = (agent_module.__file__ or "").replace(".pyc", ".py")
    with open(src) as f:
        body = f.read()

    assert "turn_detector = MultilingualModel()" in body, (
        "MultilingualModel must be constructed inline in session(ctx), not "
        "in prewarm(proc). Its __init__ calls get_job_context().inference_"
        "executor (turn_detector/base.py:211) which only resolves inside an "
        "entrypoint — prewarming it crashes the worker with 'no job context "
        "found'. Matches the canonical livekit/agents basic_agent.py pattern."
    )
    assert "turn_detection=turn_detector" in body, (
        "AgentSession must wire turn_detection=turn_detector (the locally-"
        "constructed instance held for the language-logging handler)."
    )
    assert 'proc.userdata["turn_detector"] = MultilingualModel()' not in body, (
        "MultilingualModel must NOT be prewarmed — see the regression that "
        "shipped in 0.26.6 / 0.26.7 ('no job context found' crash)."
    )
    assert (
        "max_endpointing_delay=4.0" in body
    ), "AgentSession must set max_endpointing_delay=4.0 — see plan"
    assert (
        "from livekit.plugins.turn_detector.multilingual import MultilingualModel"
        in body
    ), "MultilingualModel import missing"
