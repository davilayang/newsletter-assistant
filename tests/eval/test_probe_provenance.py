"""Offline tests for scripts/check_probe_provenance.py and the loader's
``provenance`` field. Prod events are canned; nothing here touches the network."""

import importlib.util

from pathlib import Path

import pytest

from eval.merge_gates.turn_decisions.loader import (
    AssistantTurn,
    Probe,
    ToolCallSpec,
    ToolTurn,
    UserTurn,
)

_PATH = Path(__file__).parent.parent.parent / "scripts" / "check_probe_provenance.py"
_spec = importlib.util.spec_from_file_location("check_probe_provenance", _PATH)
assert _spec and _spec.loader
cpp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpp)

EVENTS = [
    {"seq": 1, "type": "assistant_msg", "content": "Hello", "tool_call_ref": None},
    {"seq": 2, "type": "user_msg", "content": "Read it", "tool_call_ref": None},
    {"seq": 3, "type": "tool_call", "content": None, "tool_call_ref": 7},
    {"seq": 4, "type": "tool_result", "content": None, "tool_call_ref": 7},
    {"seq": 5, "type": "assistant_msg", "content": "Summary", "tool_call_ref": None},
    {"seq": 6, "type": "user_msg", "content": "Okay.", "tool_call_ref": None},
    {"seq": 7, "type": "user_msg", "content": "What design?", "tool_call_ref": None},
]
TOOL_CALLS = {7: {"tool_name": "fetch", "arguments": '{"id": "x"}', "result": "BODY"}}

GREETING = AssistantTurn(role="assistant", content="Hello")
ASK = UserTurn(role="user", content="Read it")
CALL = AssistantTurn(
    role="assistant", tool_calls=[ToolCallSpec(name="fetch", arguments='{"id": "x"}')]
)
RESULT = ToolTurn(role="tool", content="BODY", tool_call_name="fetch")
SUMMARY = AssistantTurn(role="assistant", content="Summary")
OKAY = UserTurn(role="user", content="Okay.")
Q = UserTurn(role="user", content="What design?")


def level(turns, seqs=(7,)):
    return cpp.compute_level(turns, EVENTS, TOOL_CALLS, list(seqs))[0]


def test_verbatim_is_level_4():
    assert level([GREETING, ASK, CALL, RESULT, SUMMARY, OKAY, Q]) == 4


def test_tool_result_off_by_one_char_is_not_level_4():
    bad = ToolTurn(role="tool", content="BODy", tool_call_name="fetch")
    assert level([GREETING, ASK, CALL, bad, SUMMARY, OKAY, Q]) == 2


def test_dropped_context_is_level_3():
    assert level([GREETING, ASK, Q]) == 3


def test_invented_context_is_level_2():
    invented = AssistantTurn(role="assistant", content="Invented summary")
    assert level([GREETING, ASK, invented, Q]) == 2


def test_changed_user_text_is_level_1_with_ratio():
    changed = UserTurn(role="user", content="What designs?")
    lvl, detail = cpp.compute_level([GREETING, changed], EVENTS, TOOL_CALLS, [7])
    assert lvl == 1 and "ratio" in detail


def test_two_turn_tail_cites_both_seqs():
    assert level([GREETING, ASK, CALL, RESULT, SUMMARY, OKAY, Q], (6, 7)) == 4


def test_case_ending_on_a_tool_result_cites_the_decision_point():
    """Seq 5 is the event the agent produces next, so everything before it is
    the scripted context and must match prod byte for byte."""
    assert level([GREETING, ASK, CALL, RESULT], (5,)) == 4


def _probe(description, provenance, variations=()):
    return Probe(
        name="p",
        description=description,
        turns=[GREETING, ASK, CALL, RESULT, SUMMARY, OKAY, Q],
        variations=list(variations),
        provenance=provenance,
    )


def _fetch(_session):
    return EVENTS, TOOL_CALLS


def test_false_declared_level_breaches():
    p = _probe("x", {"base": "L3 prod:s:7"})
    assert cpp.check_probe(p, [p], _fetch)[1]


def test_true_declared_level_passes():
    p = _probe("x", {"base": "L4 prod:s:7"})
    assert cpp.check_probe(p, [p], _fetch)[1] == []


def test_l0_needs_the_word_synthetic():
    p = _probe("plain", {"base": "L0 synthetic"})
    assert cpp.check_probe(p, [p], _fetch)[1]
    p = _probe("a synthetic case", {"base": "L0 synthetic"})
    assert cpp.check_probe(p, [p], _fetch)[1] == []


def test_recorded_probe_needs_base_level_3():
    p = _probe("A recorded production failure", {"base": "L2 prod:s:7"})
    # declared L2 is false (computed L4) AND the recorded rule needs >= 3
    assert len(cpp.check_probe(p, [p], _fetch)[1]) >= 1


def test_synthetic_variation_of_l4_base_is_l0_not_l4():
    p = _probe("x", {"base": "L4 prod:s:7", "variations": ["L4 prod:s:7"]}, ["fresh"])
    v = p.model_copy(deep=True, update={"variations": [], "name": "p::fresh"})
    v.turns[-1] = UserTurn(role="user", content="fresh")
    assert cpp.check_probe(p, [p, v], _fetch)[1]


def test_loader_rejects_bad_tag_and_length_mismatch():
    with pytest.raises(ValueError):
        _probe("x", {"base": "L9 nonsense"})
    with pytest.raises(ValueError):
        _probe("x", {"base": "L0 synthetic", "variations": ["L0 synthetic"]})


def test_unreachable_datasette_exits_2_not_1(monkeypatch):
    monkeypatch.setattr(cpp, "DATASETTE", "https://nonexistent.invalid/x.json")
    with pytest.raises(SystemExit) as exc:
        cpp.query("select 1")
    assert exc.value.code == 2


def test_datasette_error_payload_exits_2(monkeypatch):
    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b'{"ok": false, "error": "no such table"}'

    monkeypatch.setattr(cpp.urllib.request, "urlopen", lambda *a, **k: R())
    with pytest.raises(SystemExit) as exc:
        cpp.query("select 1")
    assert exc.value.code == 2


def test_case_ending_on_a_tool_result_must_cite_an_agent_event():
    """Seq 4 is a tool result, neither a user line nor anything the agent
    produced, so the citation names no decision point and cannot pass as a
    trimmed prefix."""
    lvl, detail = cpp.compute_level(
        [GREETING, ASK, CALL, RESULT], EVENTS, TOOL_CALLS, [4]
    )
    assert lvl == 1 and "agent" in detail


def test_case_ending_on_a_tool_result_citing_its_user_line_is_level_2():
    """Citing the prod user line, not an agent event, claims only that line: the
    tool chain after it is scripted, so the case is a real line moved (L2)."""
    invented = ToolTurn(role="tool", content="OTHER", tool_call_name="fetch")
    assert level([GREETING, ASK, CALL, invented], (2,)) == 2


def test_case_ending_on_a_tool_result_with_a_changed_user_line_is_level_1():
    changed = UserTurn(role="user", content="Read it now")
    assert level([GREETING, changed, CALL, RESULT], (2,)) == 1
