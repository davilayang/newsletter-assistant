"""Each verification check posts on its own, so neither can sink the other.

Two independent checks run on the post-session thread: claims→source (are the
sub-agent's committed claims real?) and prose→claims (is the spoken turn
faithful to them?). They share nothing but a session id. Composing their
results into one posted dict would couple them — a failure in either would
strand the other's completed work — so each posts its own scores and logs its
own failure.
"""

import agent.evaluators.run as run


def _capture(monkeypatch):
    posted = {}
    monkeypatch.setattr(
        run,
        "post_scores_to_langfuse",
        lambda session_id, scores, **kw: posted.update(scores),
    )
    return posted


async def _boom(session_id, *a, **kw):
    raise RuntimeError("judge exploded")


def test_prose_claims_still_posts_when_claims_source_fails(monkeypatch):
    async def prose_claims(session_id, *a, **kw):
        return {"spoken_faithful": 0.8}

    posted = _capture(monkeypatch)
    monkeypatch.setattr(run, "score_answer_verification", _boom)
    monkeypatch.setattr(run, "score_spoken_faithfulness", prose_claims)
    run._post_verification_scores("s1", trace_id="t", langfuse=object())
    assert posted == {"spoken_faithful": 0.8}


def test_claims_source_still_posts_when_prose_claims_fails(monkeypatch):
    async def claims_source(session_id, *a, **kw):
        return {"answer_fabrication_free": 1.0}

    posted = _capture(monkeypatch)
    monkeypatch.setattr(run, "score_answer_verification", claims_source)
    monkeypatch.setattr(run, "score_spoken_faithfulness", _boom)
    run._post_verification_scores("s1", trace_id="t", langfuse=object())
    assert posted == {"answer_fabrication_free": 1.0}
