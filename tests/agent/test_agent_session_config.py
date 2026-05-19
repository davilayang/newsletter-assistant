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

    assert 'turn_detection=ctx.proc.userdata["turn_detector"]' in body, (
        "AgentSession must wire turn_detection from prewarmed userdata. "
        "Inline MultilingualModel() in session() pays ~400MB model-load "
        "cost per cold session and reads languages.json at __init__ — "
        "both must happen in prewarm()."
    )
    assert 'proc.userdata["turn_detector"] = MultilingualModel()' in body, (
        "prewarm(proc) must instantiate MultilingualModel into "
        'proc.userdata["turn_detector"] so the model loads once at worker '
        "boot, not on every cold session."
    )
    assert (
        "max_endpointing_delay=4.0" in body
    ), "AgentSession must set max_endpointing_delay=4.0 — see plan"
    assert (
        "from livekit.plugins.turn_detector.multilingual import MultilingualModel"
        in body
    ), "MultilingualModel import missing"
