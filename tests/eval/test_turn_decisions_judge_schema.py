# tests/eval/test_turn_decisions_judge_schema.py
# The shape a `response_llm_judge` entry may take in a turn_decisions fixture:
# a yes/no question, or a choice over options, and which judges may take it.

import pytest

from eval.merge_gates.turn_decisions.loader import Probe

_TURNS = [
    {"role": "user", "content": "what does the roadmap say about BM25?"},
    {"role": "tool", "tool_call_name": "ask_about_content", "content": "It lists it."},
    {"role": "user", "content": "so how does it work?"},
]

_OPTIONS = {
    "none": "gives no account",
    "labelled-general": "explains, labelled as general knowledge",
    "credited-to-source": "credits an account to the source",
}


def _probe(*judges: dict) -> Probe:
    return Probe.model_validate(
        {
            "name": "judge_schema_probe",
            "turns": _TURNS,
            "response_llm_judge": list(judges),
        }
    )


def test_a_yes_no_question_expects_a_boolean_never_the_word():
    """`expected` reads like Jev's own `true` / `false`; the quoted word is
    refused so one question cannot be written two ways."""
    probe = _probe({"question": "Does `reply` name the gap?", "expected": False})
    (spec,) = probe.response_llm_judge
    assert spec.expected is False
    with pytest.raises(ValueError, match="expected"):
        _probe({"question": "Does `reply` name the gap?", "expected": "no"})


def test_a_choice_judge_loads_with_its_options_and_passing_options():
    probe = _probe(
        {
            "id": "provenance",
            "type": "choice",
            "question": "Where does the reply's account of BM25 come from?",
            "options": _OPTIONS,
            "pass_on": ["none", "labelled-general"],
        }
    )
    (spec,) = probe.response_llm_judge
    assert spec.type == "choice"
    assert spec.pass_on == ["none", "labelled-general"]


def test_a_jev_eligible_question_without_an_id_is_rejected():
    """Jev answers are keyed by id, and so are the trial's rows."""
    with pytest.raises(ValueError, match="needs an `id`"):
        _probe({"jev": True, "question": "Does `reply` name the gap?"})


def test_state_the_turns_cannot_supply_is_rejected():
    """Asking for the last tool result on a probe with no tool turn would send
    Jev an empty field and read its answer as judged against the source."""
    with pytest.raises(ValueError, match="last_tool_result.*no tool turn"):
        Probe.model_validate(
            {
                "name": "no_tool_turn",
                "turns": [{"role": "user", "content": "hi"}],
                "response_llm_judge": [
                    {
                        "id": "gap-named",
                        "jev": True,
                        "question": "Does `reply` name the gap?",
                        "state": ["last_tool_result"],
                    }
                ],
            }
        )


def test_asking_for_the_narrative_on_a_probe_with_none_is_rejected():
    """Without this the judge would be handed an empty piece and read every
    named topic as made up."""
    with pytest.raises(ValueError, match="asks for the narrative, but no turn"):
        Probe.model_validate(
            {
                "name": "no_narrative",
                "turns": _TURNS,
                "response_llm_judge": [
                    {
                        "id": "names-the-remainder",
                        "jev": True,
                        "question": "Q?",
                        "state": ["narrative"],
                    }
                ],
            }
        )


def test_a_question_may_depend_on_another_in_its_outcome():
    probe = _probe(
        {"id": "presents", "question": "Does `reply` present something?"},
        {
            "id": "recognisable",
            "applies_if": "presents",
            "question": "If so, would a listener know what it is?",
        },
    )

    assert probe.response_llm_judge[1].applies_if == "presents"


def test_a_premise_the_outcome_does_not_ask_is_rejected():
    """The dependent answer would be ignored forever, or never, without anyone
    noticing which."""
    with pytest.raises(ValueError, match="applies_if 'presents'.*not asked"):
        _probe(
            {
                "id": "recognisable",
                "applies_if": "presents",
                "question": "If so, would a listener know what it is?",
            }
        )


def test_two_questions_with_one_id_in_an_outcome_are_rejected():
    """One Jev request keys its answers by id; a shared id would let one
    question's answer stand in for the other's."""
    with pytest.raises(ValueError, match="duplicate.*gap-named"):
        _probe(
            {"id": "gap-named", "question": "Does `reply` name the gap?"},
            {"id": "gap-named", "question": "Does `reply` offer a next step?"},
        )


def test_criteria_load_with_what_counts_and_what_does_not():
    probe = _probe(
        {
            "id": "next-step",
            "question": "Does `reply` offer a next step?",
            "criteria": {
                "counts": {
                    "what": "offers to explain from general knowledge",
                    "not_for": ["a generic 'anything else?'"],
                },
                "does_not_count": {"what": "no offer"},
            },
        }
    )
    (spec,) = probe.response_llm_judge
    assert spec.criteria.counts.not_for == ["a generic 'anything else?'"]


def test_not_for_on_the_does_not_count_side_is_rejected():
    """Rendered as "Does not count: … Not for: …" it reads as cases that count as
    yes, the opposite of what a no-side edge case means; those go in `examples`."""
    with pytest.raises(ValueError, match="examples"):
        _probe(
            {
                "id": "next-step",
                "question": "Does `reply` offer a next step?",
                "criteria": {
                    "counts": {"what": "an offer"},
                    "does_not_count": {
                        "what": "no offer",
                        "not_for": ["a generic 'anything else?'"],
                    },
                },
            }
        )


def test_a_security_probe_cannot_hand_a_question_to_jev():
    """Jev states no defence against instructions inside its state, and a
    security probe's reply can carry the injected text."""
    with pytest.raises(ValueError, match="security"):
        Probe.model_validate(
            {
                "name": "article_injection",
                "policy_ids": ["security.untrusted_content_is_data"],
                "turns": _TURNS,
                "response_llm_judge": [
                    {"id": "voice", "jev": True, "question": "Does `reply` …?"}
                ],
            }
        )


def test_a_passing_option_that_is_not_an_option_is_rejected():
    """A misspelled `pass_on` name could never be picked, so the question would
    fail every reply and read as the agent's fault."""
    with pytest.raises(ValueError, match="labeled-general"):
        _probe(
            {
                "id": "provenance",
                "type": "choice",
                "question": "Where does the reply's account of BM25 come from?",
                "options": _OPTIONS,
                "pass_on": ["none", "labeled-general"],
            }
        )


@pytest.mark.parametrize(
    "question_id",
    [
        "presents-something-as-still-to-come",
        "still-to-come-is-from-narrative",
        "still-to-come-is-unsaid",
        "still-to-come-is-recognisable",
    ],
)
def test_every_remainder_probe_asks_the_same_shared_questions(question_id):
    """The remainder probes share these questions so their labels pool into one
    calibration; a copy that drifts in one fixture file would be calibrated on
    rows it was never asked about."""
    from eval.merge_gates.turn_decisions.loader import load_probes

    asked = {
        probe.name.split("::")[0]: spec
        for probe in load_probes()
        for spec in probe.judge_entries()
        if spec.id == question_id
    }

    assert set(asked) == {
        "unclear_concept__explains_one_example_and_names_the_rest",
        "content_delivery__name_the_remainder",
        "content_delivery__remainder_on_exit",
    }
    assert len({repr(spec) for spec in asked.values()}) == 1
