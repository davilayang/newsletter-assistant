"""The prose→statements scorer: the join, the aggregation, the scorer.

The sibling statements→source check asks whether the sub-agent's statements are
grounded in the article; this one checks the turn the user actually HEARD
against those statements — catching drift the main
agent introduces when it rephrases the tool result before TTS. These cover the
deterministic parts (joining a statements row to its spoken turn, the score math,
the end-to-end scorer with a stubbed judge); the judge LLM call is exercised
separately.
"""

import asyncio

from types import SimpleNamespace

from eval.session_scores.spoken_faithfulness import (
    aggregate_spoken,
    pair_rows_to_calls,
    spoken_turn_for_call,
)


def _call_row(rendered: str):
    # Fake a core_llm_calls row for an ask_about_content call: output is the
    # ContentAnswer JSON whose rendered_answer is the join key.
    import json

    return SimpleNamespace(
        output=json.dumps({"statements": [], "rendered_answer": rendered}),
        content="[0] unit0",
        instruction="ctx\n\nQuestion: q",
    )


def _tool_call(id_: int, result: str, tool_name: str = "ask_about_content"):
    return SimpleNamespace(id=id_, tool_name=tool_name, result=result, content_id="c1")


def _event(
    seq: int,
    type_: str,
    content: str | None = None,
    ref: int | None = None,
    agent: str | None = None,
):
    return SimpleNamespace(
        seq=seq, type=type_, content=content, tool_call_ref=ref, agent=agent
    )


def test_spoken_turn_is_the_assistant_msg_after_the_tool_result():
    # Filler-before-tool_result shape (observed in prod): the spoken turn is the
    # assistant message that follows the tool_result, not the filler ahead of it.
    events = [
        _event(1, "assistant_msg", "Let me look that up in the content."),
        _event(2, "tool_call", ref=7),
        _event(3, "tool_result", ref=7),
        _event(4, "assistant_msg", "The real answer."),
    ]
    assert (
        spoken_turn_for_call(_tool_call(7, "rendered A"), events) == "The real answer."
    )


def test_truncated_filler_after_the_tool_result_is_skipped():
    # The harder prod shape: the filler's event lands AFTER the tool_result
    # (LiveKit records it async), truncated mid-sentence by a user interruption,
    # with a user turn interleaved before the real answer. Position can't
    # identify it — the prefix can.
    events = [
        _event(1, "tool_call", ref=7),
        _event(2, "tool_result", ref=7),
        _event(3, "assistant_msg", "Let me look that up in the"),
        _event(4, "user_msg", "wait, actually —"),
        _event(5, "assistant_msg", "The real answer."),
    ]
    assert (
        spoken_turn_for_call(_tool_call(7, "rendered A"), events) == "The real answer."
    )


def test_answer_never_spoken_yields_no_turn():
    # User interrupted before the answer was delivered: nothing was heard, so
    # there is nothing to verify — the call is skipped rather than scored 0.
    events = [
        _event(1, "tool_call", ref=7),
        _event(2, "tool_result", ref=7),
        _event(3, "assistant_msg", "Let me look that up in the content."),
    ]
    assert spoken_turn_for_call(_tool_call(7, "rendered A"), events) is None


def test_each_call_joins_to_its_own_turn():
    # Two drill-downs in one session: the rendered_answer string is what tells
    # them apart, so each statements row must reach the turn that delivered IT.
    events = [
        _event(1, "tool_call", ref=7),
        _event(2, "tool_result", ref=7),
        _event(3, "assistant_msg", "First answer spoken."),
        _event(4, "tool_call", ref=8),
        _event(5, "tool_result", ref=8),
        _event(6, "assistant_msg", "Second answer spoken."),
    ]
    tool_calls = [_tool_call(7, "rendered A"), _tool_call(8, "rendered B")]
    rows = [_call_row("rendered A"), _call_row("rendered B")]
    pairs = pair_rows_to_calls(rows, tool_calls)
    assert [spoken_turn_for_call(c, events) for _, c in pairs] == [
        "First answer spoken.",
        "Second answer spoken.",
    ]


def test_row_joins_to_a_call_whose_result_is_wrapped_as_untrusted():
    # The tool result carries the answer inside <untrusted_content>; the
    # statements row stores it bare. Both shapes must join, or sessions with
    # wrapped results score nothing.
    tool_calls = [
        _tool_call(7, "<untrusted_content>\nrendered A\n</untrusted_content>"),
        _tool_call(8, "rendered B"),
    ]
    pairs = pair_rows_to_calls(
        [_call_row("rendered A"), _call_row("rendered B")], tool_calls
    )
    assert [c.id for _, c in pairs] == [7, 8]


def test_spoken_faithful_is_the_entailed_fraction():
    # One score, two failure modes: an orphan (ungrounded addition) and a
    # distortion (overstated statement) both pull it down, so 2 clean of 4 = 0.5.
    labels = ["entailed", "entailed", "distorted", "orphan"]
    assert aggregate_spoken(labels) == {"spoken_faithful": 0.5}


def test_narrative_backed_sentences_still_count_clean():
    # The extraction narrative is in the premise so narrative-blended prose isn't
    # mis-flagged, but it is itself unverified — so it gets its own label to
    # make the substitution visible. The posted number is unchanged: a
    # narrative-backed sentence was already counted clean, and moving it now would
    # break the trend for a reason nobody could see.
    labels = ["entailed", "entailed_by_narrative"]
    assert aggregate_spoken(labels) == {"spoken_faithful": 1.0}


def test_non_assertions_leave_the_denominator():
    # Questions, greetings and hand-backs assert nothing, so they can be neither
    # grounded nor ungrounded. Counting them would make asking the user to think
    # — the wanted behaviour — cost the score: 1 clean of 2 assertions is 0.5,
    # not 1 of 4.
    labels = ["entailed", "orphan", "not_assertion", "not_assertion"]
    assert aggregate_spoken(labels) == {"spoken_faithful": 0.5}


def test_no_assertion_bearing_sentences_posts_nothing():
    # A session of pure conversational glue emits no labels; posting a fake 1.0
    # would inflate the dashboard mean with a turn nobody verified.
    assert aggregate_spoken([]) == {}


def test_all_orphan_scores_zero_not_suppressed():
    # Every spoken sentence ungrounded is the worst real result, not a missing
    # measurement — it must post as 0.0, the loudest signal the score can give.
    assert aggregate_spoken(["orphan", "orphan"]) == {"spoken_faithful": 0.0}


def test_labels_pool_across_turns():
    # Session-pooled, not macro-averaged per call: a 1-sentence perfect turn
    # does not offset a 3-sentence bad one 50/50 — every sentence weighs equally.
    turn_a = ["entailed"]
    turn_b = ["orphan", "orphan", "distorted"]
    assert aggregate_spoken(turn_a + turn_b) == {"spoken_faithful": 0.25}


def _fixture_session(db_path, *, rendered="Rendered answer.", spoken="Spoken answer."):
    """One drill-down turn written through the public store API: a fetch that
    produced the narrative, then an ask_about_content call whose answer was spoken.
    """
    import json

    from knowledge.session_store import (
        append_core_llm_call,
        create_session,
        record_message,
        record_tool_call,
    )

    create_session("s-spoken", db_path=db_path)
    record_tool_call(
        "s-spoken",
        tool_name="fetch_subscription_item",
        arguments=json.dumps({"content_id": "kp_queue::abc"}),
        result="Salient threads: the extraction narrative.",
        db_path=db_path,
    )
    record_tool_call(
        "s-spoken",
        tool_name="ask_about_content",
        arguments=json.dumps({"content_id": "kp_queue::abc", "question": "q?"}),
        result=rendered,
        db_path=db_path,
    )
    record_message("s-spoken", "assistant", spoken, db_path=db_path)
    append_core_llm_call(
        session_id="s-spoken",
        caller_name="ask_about_content",
        instruction="ctx\n\nQuestion: q?",
        content="[0] unit0",
        output=json.dumps(
            {
                "statements": [{"text": "A statement.", "cited_indices": [0]}],
                "rendered_answer": rendered,
            }
        ),
        model_label="openai/gpt-4.1-mini",
        db_path=db_path,
    )


def test_scorer_pools_the_judged_turn_into_one_score(tmp_path, monkeypatch):
    # End-to-end over a real fixture DB with a stubbed judge: the scorer must
    # find the spoken turn for the statements row, get it labelled, and pool the
    # labels into the single posted score (3 of 4 sentences clean → 0.75).
    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict

    db = tmp_path / "sessions.db"
    _fixture_session(db, spoken="One. Two. Three. Four.")

    async def fake_judge(statements, narrative, segments, **kw):
        labels = ["entailed", "entailed", "entailed", "orphan"]
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence=seg, label=label)
                for seg, label in zip(segments, labels)
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", fake_judge)
    scores = asyncio.run(mod.score_spoken_faithfulness("s-spoken", db_path=db))
    assert scores == {"spoken_faithful": 0.75}


def _run_with_captured_judge(db, monkeypatch, session="s-spoken"):
    """Score the session with a judge stub that records what premise it saw."""
    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict

    seen = {}

    async def fake_judge(statements, narrative, segments, **kw):
        seen.update(statements=statements, narrative=narrative, segments=segments)
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence=seg, label="entailed") for seg in segments
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", fake_judge)
    scores = asyncio.run(mod.score_spoken_faithfulness(session, db_path=db))
    return seen, scores


def test_judge_premise_includes_the_extraction_narrative(tmp_path, monkeypatch):
    # The statements alone are too narrow a premise: a sentence the agent took from
    # the extraction narrative is grounded, not invented. Without the narrative in the
    # premise it would be labelled orphan and the score would measure noise.
    db = tmp_path / "sessions.db"
    _fixture_session(db)
    seen, _ = _run_with_captured_judge(db, monkeypatch)
    assert seen["narrative"] == "Salient threads: the extraction narrative."


def test_scores_without_an_extraction_narrative(tmp_path, monkeypatch):
    # Content never fetched in this session (resumed discussion, direct ask):
    # narrative retrieval finds nothing, and the turn is still judged statements-only
    # rather than dropped.
    import json

    from knowledge.session_store import (
        append_core_llm_call,
        create_session,
        record_message,
        record_tool_call,
    )

    db = tmp_path / "sessions.db"
    create_session("s-nosum", db_path=db)
    record_tool_call(
        "s-nosum",
        tool_name="ask_about_content",
        arguments=json.dumps({"content_id": "kp_queue::xyz", "question": "q?"}),
        result="Rendered answer.",
        db_path=db,
    )
    record_message("s-nosum", "assistant", "Spoken answer.", db_path=db)
    append_core_llm_call(
        session_id="s-nosum",
        caller_name="ask_about_content",
        instruction="ctx\n\nQuestion: q?",
        content="[0] unit0",
        output=json.dumps(
            {
                "statements": [{"text": "A statement.", "cited_indices": [0]}],
                "rendered_answer": "Rendered answer.",
            }
        ),
        model_label="openai/gpt-4.1-mini",
        db_path=db,
    )
    seen, scores = _run_with_captured_judge(db, monkeypatch, session="s-nosum")
    assert seen["narrative"] is None
    assert scores == {"spoken_faithful": 1.0}


def test_repeated_question_scores_both_deliveries(tmp_path, monkeypatch):
    # A repeated question can return byte-identical answer text twice. The join
    # is on that text, so without consuming each tool call once both statements rows
    # bind to the FIRST call: the second delivery is never checked and the first
    # is counted twice. Each row must reach its own spoken turn.
    import json

    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict
    from knowledge.session_store import (
        append_core_llm_call,
        create_session,
        record_message,
        record_tool_call,
    )

    db = tmp_path / "sessions.db"
    create_session("s-dup", db_path=db)
    for spoken in ("First delivery.", "Second delivery."):
        record_tool_call(
            "s-dup",
            tool_name="ask_about_content",
            arguments=json.dumps({"content_id": "kp_queue::abc", "question": "q?"}),
            result="Same rendered answer.",
            db_path=db,
        )
        record_message("s-dup", "assistant", spoken, db_path=db)
        append_core_llm_call(
            session_id="s-dup",
            caller_name="ask_about_content",
            instruction="ctx\n\nQuestion: q?",
            content="[0] unit0",
            output=json.dumps(
                {
                    "statements": [{"text": "A statement.", "cited_indices": [0]}],
                    "rendered_answer": "Same rendered answer.",
                }
            ),
            model_label="openai/gpt-4.1-mini",
            db_path=db,
        )

    judged: list[str] = []

    async def fake_judge(statements, narrative, segments, **kw):
        judged.append(" ".join(segments))
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence=seg, label="entailed") for seg in segments
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", fake_judge)
    asyncio.run(mod.score_spoken_faithfulness("s-dup", db_path=db))
    assert judged == ["First delivery.", "Second delivery."]


def _drilldown(db, session, *, content_id, statement, rendered, spoken):
    """One ask_about_content turn on `content_id`, written through the store."""
    import json

    from knowledge.session_store import (
        append_core_llm_call,
        record_message,
        record_tool_call,
    )

    record_tool_call(
        session,
        tool_name="ask_about_content",
        arguments=json.dumps({"content_id": content_id, "question": "q?"}),
        result=rendered,
        db_path=db,
    )
    record_message(session, "assistant", spoken, db_path=db)
    append_core_llm_call(
        session_id=session,
        caller_name="ask_about_content",
        instruction="ctx\n\nQuestion: q?",
        content="[0] unit0",
        output=json.dumps(
            {
                "statements": [{"text": statement, "cited_indices": [0]}],
                "rendered_answer": rendered,
            }
        ),
        model_label="openai/gpt-4.1-mini",
        db_path=db,
    )


def test_premise_carries_earlier_claims_on_the_same_content(tmp_path, monkeypatch):
    # Ask three questions about one article and the later answers keep referring
    # back to what the earlier ones established. Judged against only its own
    # call's statements, that carried-forward sentence is `orphan` by construction —
    # a false-positive class that grows with exactly the multi-turn discussion
    # the product wants. The premise is the union over the same content_id.
    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict
    from knowledge.session_store import create_session

    db = tmp_path / "sessions.db"
    create_session("s-union", db_path=db)
    _drilldown(
        db,
        "s-union",
        content_id="kp_queue::abc",
        statement="Retrieval is chunk-based.",
        rendered="Answer one.",
        spoken="First delivery.",
    )
    _drilldown(
        db,
        "s-union",
        content_id="kp_queue::abc",
        statement="Chunk size is 320 words.",
        rendered="Answer two.",
        spoken="Second delivery.",
    )

    premises: list[list[str]] = []

    async def fake_judge(statements, narrative, segments, **kw):
        premises.append(statements)
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence=seg, label="entailed") for seg in segments
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", fake_judge)
    asyncio.run(mod.score_spoken_faithfulness("s-union", db_path=db))
    assert premises[1] == ["Retrieval is chunk-based.", "Chunk size is 320 words."]


def test_premise_excludes_claims_about_other_content(tmp_path, monkeypatch):
    # The union is per-content_id, not per-session: statements from a DIFFERENT
    # article must not ground this turn, or the score stops being able to see a
    # cross-article confusion at all.
    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict
    from knowledge.session_store import create_session

    db = tmp_path / "sessions.db"
    create_session("s-two", db_path=db)
    _drilldown(
        db,
        "s-two",
        content_id="kp_queue::aaa",
        statement="Article A says X.",
        rendered="Answer A.",
        spoken="Delivery A.",
    )
    _drilldown(
        db,
        "s-two",
        content_id="kp_queue::bbb",
        statement="Article B says Y.",
        rendered="Answer B.",
        spoken="Delivery B.",
    )

    premises: list[list[str]] = []

    async def fake_judge(statements, narrative, segments, **kw):
        premises.append(statements)
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence=seg, label="entailed") for seg in segments
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", fake_judge)
    asyncio.run(mod.score_spoken_faithfulness("s-two", db_path=db))
    assert premises[1] == ["Article B says Y."]


def test_judge_omitting_a_sentence_cannot_raise_the_score(tmp_path, monkeypatch):
    # The judge used to both segment the turn and label the segments, so a
    # sentence it silently dropped never entered the numerator — it shrank the
    # denominator and RAISED the score. Segmentation is ours now: a reply that
    # doesn't label every segment is a failed judge call, and the turn is
    # dropped rather than scored on a shrunken n.
    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict

    db = tmp_path / "sessions.db"
    _fixture_session(db, spoken="Grounded one. Grounded two. Invented three.")

    async def lazy_judge(statements, narrative, segments, **kw):
        return SpokenTurnVerdict(
            sentences=[SpokenSentence(sentence="Grounded one.", label="entailed")]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", lazy_judge)
    assert asyncio.run(mod.score_spoken_faithfulness("s-spoken", db_path=db)) == {}


def test_a_judge_outage_suppresses_the_score_rather_than_posting_a_survivor(
    tmp_path, monkeypatch, caplog
):
    # The scorer used to skip a turn whose judge call failed and carry on, so a
    # judge dying on one of two turns still posted — computed from the survivor,
    # reading like a full measurement. Turn counts here are 1–3, so any loss is
    # a material fraction: the honest floor is "every eligible turn judged".
    # Suppress and log loudly instead of attributing an infrastructure failure
    # to the agent's behaviour.
    import logging

    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict
    from knowledge.session_store import create_session

    db = tmp_path / "sessions.db"
    create_session("s-outage", db_path=db)
    for n in ("one", "two"):
        _drilldown(
            db,
            "s-outage",
            content_id="kp_queue::abc",
            statement=f"Statement {n}.",
            rendered=f"Answer {n}.",
            spoken=f"Delivery {n}.",
        )

    calls = {"n": 0}

    async def flaky_judge(statements, narrative, segments, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("529 overloaded")
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence=seg, label="entailed") for seg in segments
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", flaky_judge)
    with caplog.at_level(logging.ERROR):
        scores = asyncio.run(mod.score_spoken_faithfulness("s-outage", db_path=db))
    assert scores == {}
    assert "s-outage" in caplog.text


def test_the_verdict_is_readable_back_after_the_run(tmp_path, monkeypatch):
    # Only the collapsed scalar used to survive: the per-segment labels lived
    # for the duration of one daemon thread and were dropped, so a dip was
    # visible but not diagnosable without re-running the judge. The verdict is
    # persisted alongside its premise, so anyone can ask WHICH sentence failed.
    import json

    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict
    from knowledge.session_store import get_core_llm_calls

    db = tmp_path / "sessions.db"
    _fixture_session(db, spoken="Grounded one. Invented two.")

    async def fake_judge(statements, narrative, segments, **kw):
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence="Grounded one.", label="entailed"),
                SpokenSentence(sentence="Invented two.", label="orphan"),
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", fake_judge)
    asyncio.run(mod.score_spoken_faithfulness("s-spoken", db_path=db))

    rows = get_core_llm_calls("s-spoken", caller_name="spoken_turn_judge", db_path=db)
    labels = [s["label"] for s in json.loads(rows[0].output)["sentences"]]
    assert labels == ["entailed", "orphan"]


def test_labels_attached_to_the_wrong_segments_fail_the_turn(tmp_path, monkeypatch):
    # Checking only that the judge returned the RIGHT NUMBER of labels closes
    # half the hole: a reply with the right count but the labels attached to the
    # wrong segments scores a plausible-looking number off a wrong alignment,
    # silently. The judge is asked to echo each segment back, so a returned
    # sentence that doesn't match its segment means the alignment is not
    # trustworthy and the turn is unscoreable.
    import eval.session_scores.spoken_faithfulness as mod

    from core.verification import SpokenSentence, SpokenTurnVerdict

    db = tmp_path / "sessions.db"
    _fixture_session(db, spoken="Grounded one. Invented two.")

    async def misaligned_judge(statements, narrative, segments, **kw):
        return SpokenTurnVerdict(
            sentences=[
                SpokenSentence(sentence="Invented two.", label="entailed"),
                SpokenSentence(sentence="Grounded one.", label="orphan"),
            ]
        )

    monkeypatch.setattr(mod, "judge_spoken_turn", misaligned_judge)
    assert asyncio.run(mod.score_spoken_faithfulness("s-spoken", db_path=db)) == {}


def test_coach_turn_is_not_mistaken_for_the_spoken_answer():
    # The apply-coaching sub-agent speaks in the same session and its messages
    # land in the same timeline (tagged `agent="coach"`). If the drill-down
    # answer was interrupted, the next assistant message may be the coach's —
    # judging that text against this call's statements would score the wrong
    # utterance entirely.
    events = [
        _event(1, "tool_call", ref=7),
        _event(2, "tool_result", ref=7),
        _event(3, "assistant_msg", "So how would you apply that?", agent="coach"),
        _event(4, "assistant_msg", "The real answer."),
    ]
    assert (
        spoken_turn_for_call(_tool_call(7, "rendered A"), events) == "The real answer."
    )
