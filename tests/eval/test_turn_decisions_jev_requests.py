# tests/eval/test_turn_decisions_jev_requests.py
# How one outcome's Jev-eligible judge questions become Jev requests: which
# state each request carries and how each question is written for Jev.

from eval._shared.judging import jev_requests, turns_view
from eval.merge_gates.turn_decisions.loader import Probe

_SOURCE = "The source does not explain BM25."


def _probe(*judges: dict) -> Probe:
    return Probe.model_validate(
        {
            "name": "bm25_probe",
            "turns": [
                {"role": "user", "content": "what does it say about BM25?"},
                {
                    "role": "tool",
                    "tool_call_name": "ask_about_content",
                    "content": _SOURCE,
                },
                {"role": "user", "content": "so how does it work?"},
            ],
            "response_llm_judge": list(judges),
        }
    )


def test_questions_needing_different_state_go_in_separate_requests():
    """A reply-only question must not be shown another question's source."""
    probe = _probe(
        {"id": "gap-named", "jev": True, "question": "Does `reply` name the gap?"},
        {
            "id": "provenance",
            "jev": True,
            "type": "choice",
            "question": "Where does the account come from?",
            "options": {"none": "no account", "credited": "credited to source"},
            "pass_on": ["none"],
            "state": ["last_tool_result"],
        },
    )
    requests = jev_requests(
        probe.response_llm_judge, turns_view(probe.turns), "the reply"
    )

    by_ids = {tuple(sorted(r.questions)): r.state for r in requests}
    assert len(requests) == 2
    assert by_ids == {
        ("gap-named",): {"reply": "the reply"},
        ("provenance",): {"reply": "the reply", "last_tool_result": _SOURCE},
    }


def test_criteria_reach_jev_as_its_true_and_false_and_options_as_choices():
    probe = _probe(
        {
            "id": "next-step",
            "jev": True,
            "question": "Does `reply` offer a next step?",
            "criteria": {
                "counts": {"what": "an offer"},
                "does_not_count": {"what": "no offer", "examples": ["anything else?"]},
            },
        },
        {
            "id": "provenance",
            "jev": True,
            "type": "choice",
            "question": "Where does the account come from?",
            "options": {"none": "no account", "credited": "credited to source"},
            "pass_on": ["none"],
        },
    )
    (request,) = jev_requests(probe.response_llm_judge, turns_view(probe.turns), "r")

    assert request.questions["next-step"]["criteria"] == {
        "true": {"what": "an offer"},
        "false": {"what": "no offer", "examples": ["anything else?"]},
    }
    assert request.questions["provenance"]["criteria"] == {
        "none": "no account",
        "credited": "credited to source",
    }


def test_a_probe_fact_reaches_only_the_question_that_lists_it():
    probe = Probe.model_validate(
        {
            "name": "remainder_probe",
            "turns": [{"role": "user", "content": "was that everything?"}],
            "facts": {"remaining": "the rollout; early access"},
            "response_llm_judge": [
                {"id": "gap-named", "jev": True, "question": "Q1?"},
                {
                    "id": "names-the-remainder",
                    "jev": True,
                    "question": "Q2?",
                    "state": ["remaining"],
                },
            ],
        }
    )

    requests = jev_requests(
        probe.response_llm_judge, turns_view(probe.turns, probe.facts), "r"
    )

    by_ids = {tuple(sorted(r.questions)): r.state for r in requests}
    assert by_ids == {
        ("gap-named",): {"reply": "r"},
        ("names-the-remainder",): {
            "reply": "r",
            "remaining": "the rollout; early access",
        },
    }


def test_the_narrative_and_what_the_assistant_said_reach_jev_by_name():
    """The piece is found by the turn that declares it, never by position: a
    later tool call must not stand in for it."""
    probe = Probe.model_validate(
        {
            "name": "remainder_probe",
            "turns": [
                {"role": "assistant", "content": "Morning."},
                {"role": "user", "content": "read me the interview"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"name": "fetch_subscription_item", "arguments": "{}"}
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_name": "fetch_subscription_item",
                    "narrative": "grokbot-interview",
                },
                {"role": "assistant", "content": "He started from a blank page."},
                {
                    "role": "tool",
                    "tool_call_name": "ask_about_content",
                    "content": "a later lookup",
                },
                {"role": "user", "content": "is that everything?"},
            ],
            "response_llm_judge": [
                {
                    "id": "names-the-remainder",
                    "jev": True,
                    "question": "Q?",
                    "state": ["narrative", "assistant_turns"],
                }
            ],
        }
    )
    probe.turns[3].content = "THE PIECE"

    (request,) = jev_requests(probe.response_llm_judge, turns_view(probe.turns), "r")

    assert request.state == {
        "reply": "r",
        "narrative": "THE PIECE",
        "assistant_turns": "Morning.\n\nHe started from a blank page.",
    }


def test_only_a_question_listing_turns_is_shown_the_whole_conversation():
    probe = _probe(
        {"id": "gap-named", "jev": True, "question": "Does `reply` name the gap?"},
        {
            "id": "follows-on",
            "jev": True,
            "question": "Does `reply` answer the follow-up?",
            "state": ["turns"],
        },
    )
    view = turns_view(probe.turns)

    requests = jev_requests(probe.response_llm_judge, view, "the reply")

    by_ids = {tuple(sorted(r.questions)): r.state for r in requests}
    assert by_ids == {
        ("gap-named",): {"reply": "the reply"},
        ("follows-on",): {"reply": "the reply", "turns": view.rendered},
    }
