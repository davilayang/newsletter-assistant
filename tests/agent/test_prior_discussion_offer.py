# tests/agent/test_prior_discussion_offer.py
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
