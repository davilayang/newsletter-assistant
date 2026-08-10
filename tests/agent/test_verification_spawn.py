"""The post-session verification thread must post Stage 1 even when Stage 2 dies.

Stage 1 (claims vs source) is the calibrated trust line; Stage 2 (spoken turn
vs claims) is a newer observe-only score sharing the same daemon thread. A
shared try would let the new score's failure silently take the trusted one down
with it.
"""

import agent.evaluators.run as run


def test_stage_one_still_posts_when_spoken_scoring_fails(monkeypatch):
    async def ok(session_id, *a, **kw):
        return {"answer_fabrication_free": 1.0}

    async def boom(session_id, *a, **kw):
        raise RuntimeError("judge exploded")

    monkeypatch.setattr(run, "score_answer_verification", ok)
    monkeypatch.setattr(run, "score_spoken_faithfulness", boom)
    assert run._verification_scores("s1") == {"answer_fabrication_free": 1.0}


def test_both_stages_merge_into_one_post(monkeypatch):
    async def stage1(session_id, *a, **kw):
        return {"answer_fabrication_free": 1.0}

    async def stage2(session_id, *a, **kw):
        return {"spoken_faithful": 0.8}

    monkeypatch.setattr(run, "score_answer_verification", stage1)
    monkeypatch.setattr(run, "score_spoken_faithfulness", stage2)
    assert run._verification_scores("s1") == {
        "answer_fabrication_free": 1.0,
        "spoken_faithful": 0.8,
    }
