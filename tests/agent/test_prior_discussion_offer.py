# tests/agent/test_prior_discussion_offer.py
import pytest

from agent.tools import _common


def test_offer_empty_when_no_prior(monkeypatch):
    monkeypatch.setattr(
        _common.session_store, "get_prior_discussion", lambda cid, sid, **k: []
    )
    assert _common._prior_discussion_offer("src::a", "s1") == ""


def test_offer_contains_the_tail_turns(monkeypatch):
    monkeypatch.setattr(
        _common.session_store,
        "get_prior_discussion",
        lambda cid, sid, **k: [
            ("assistant", "the summary"),
            ("user", "but does Y hold?"),
        ],
    )
    offer = _common._prior_discussion_offer("src::a", "s1")
    assert "but does Y hold?" in offer
    assert "the summary" in offer
    assert offer.endswith("\n\n")  # separated from the extraction body that follows


def _one_turn(monkeypatch):
    monkeypatch.setattr(
        _common.session_store,
        "get_prior_discussion",
        lambda cid, sid, **k: [("assistant", "the summary")],
    )


def test_resume_mode_asks_for_unspoken_beats(monkeypatch):
    _one_turn(monkeypatch)
    offer = _common._prior_discussion_offer("src::a", "s1", resume=True)
    assert "delivery beats" in offer
    assert "at most two" in offer


def test_ordinary_mode_has_no_beats_instruction(monkeypatch):
    _one_turn(monkeypatch)
    offer = _common._prior_discussion_offer("src::a", "s1")
    assert "at most two" not in offer


@pytest.mark.parametrize("resume", [False, True])
def test_no_mode_claims_the_session_ended_mid_conversation(monkeypatch, resume):
    _one_turn(monkeypatch)
    offer = _common._prior_discussion_offer("src::a", "s1", resume=resume)
    assert "mid-conversation" not in offer


@pytest.mark.parametrize("resume", [False, True])
def test_offer_looks_up_this_piece_and_carries_every_turn(monkeypatch, resume):
    def fake(cid, sid, **k):
        assert (cid, sid) == ("src::a", "s1")
        return [("assistant", "beat one"), ("user", "go on"), ("assistant", "beat two")]

    monkeypatch.setattr(_common.session_store, "get_prior_discussion", fake)
    offer = _common._prior_discussion_offer("src::a", "s1", resume=resume)
    for text in ("beat one", "go on", "beat two"):
        assert text in offer
    assert offer.endswith("\n\n")


def test_resume_offer_empty_when_no_prior(monkeypatch):
    monkeypatch.setattr(
        _common.session_store, "get_prior_discussion", lambda cid, sid, **k: []
    )
    assert _common._prior_discussion_offer("src::a", "s1", resume=True) == ""
