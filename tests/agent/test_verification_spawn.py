"""Each verification check posts on its own, so neither can sink the other.

Two independent checks run in the post-session process: claims→source (are the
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
        return {"evidence_grounded": 1.0}

    posted = _capture(monkeypatch)
    monkeypatch.setattr(run, "score_answer_verification", claims_source)
    monkeypatch.setattr(run, "score_spoken_faithfulness", _boom)
    run._post_verification_scores("s1", trace_id="t", langfuse=object())
    assert posted == {"evidence_grounded": 1.0}


def test_spawn_hands_the_session_to_a_detached_process(monkeypatch):
    # The judges take seconds; the LiveKit worker exits about a second after
    # session end. A daemon thread dies with it (production posted zero judge
    # scores between 2026-08-03 and 2026-10-14), so the work must run in a
    # process that outlives the worker, the way the summary does.
    import sys

    from agent import tracing

    launched = []
    monkeypatch.setattr(tracing, "_trace_id", "trace-abc")
    monkeypatch.setattr(tracing, "_langfuse_client", object())
    monkeypatch.setattr(tracing, "_environment", "production")
    monkeypatch.setattr(
        run.subprocess, "Popen", lambda args, **kw: launched.append((args, kw))
    )

    run.spawn_answer_verification("session-1")

    assert launched == [
        (
            [
                sys.executable,
                "-m",
                "agent.evaluators.run",
                "session-1",
                "trace-abc",
                "production",
            ],
            {"start_new_session": True},
        )
    ]


def test_detached_entry_point_posts_judge_scores_to_the_passed_trace(monkeypatch):
    # The child has no tracing state: it must build its own Langfuse client
    # from env and tag scores with the environment the worker passed, or
    # production judge scores would land under "development".
    created = []

    class FakeLangfuse:
        def __init__(self, **kw):
            self.api = type(
                "Api",
                (),
                {
                    "scores": type(
                        "Scores", (), {"create": lambda _s, **k: created.append(k)}
                    )()
                },
            )()

        def flush(self):
            pass

    async def claims_source(session_id, *a, **kw):
        return {"evidence_grounded": 0.9}

    async def prose_claims(session_id, *a, **kw):
        return {"spoken_faithful": 0.7}

    import langfuse

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setattr(langfuse, "Langfuse", FakeLangfuse)
    monkeypatch.setattr(run, "score_answer_verification", claims_source)
    monkeypatch.setattr(run, "score_spoken_faithfulness", prose_claims)

    run.main(["session-1", "trace-abc", "production"])

    assert {(c["name"], c["value"]) for c in created} == {
        ("evidence_grounded", 0.9),
        ("spoken_faithful", 0.7),
    }
    assert {(c["trace_id"], c["environment"]) for c in created} == {
        ("trace-abc", "production")
    }
