"""Every judge question is defined once, under `fixtures/judge_questions/`, and a
probe lists it by id.

A question's meaning (its wording, criteria, state) lives in that file; what a
probe expects of it is the probe's own: `- ref: <id>` with `expected: true` or
`false`. Neither judge sees `expected`, so two probes expecting opposite answers
still judge one question one way. A copy per probe would drift instead: one id
judged two ways, and calibration, keyed by id, would mix them.
"""

from pathlib import Path

import pytest

from eval.merge_gates.turn_decisions.loader import load_probes

_SHARED = """- id: names-a-person
  question: Does `reply` name a person?
"""

_PROBES = """- name: first
  turns:
    - role: user
      content: "who said it?"
  expected_tools: []
  response_llm_judge:
    - ref: names-a-person
      expected: true
- name: second
  turns:
    - role: user
      content: "anyone named?"
  any_of:
    - expected_tools: []
      response_llm_judge:
        - ref: names-a-person
          expected: false
    - expected_tools: ["recall"]
"""


def _corpus(tmp_path: Path, probes: str = _PROBES, shared: str = _SHARED) -> Path:
    (tmp_path / "a.yaml").write_text(probes)
    (tmp_path / "judge_questions").mkdir()
    (tmp_path / "judge_questions" / "people.yaml").write_text(shared)
    return tmp_path


def _one(question: str) -> str:
    return f"""- name: only
  turns:
    - role: user
      content: "who said it?"
  expected_tools: []
  response_llm_judge:
    - {question}
"""


def test_a_reference_loads_the_question_with_the_probes_own_expectation(
    tmp_path: Path,
):
    first, second = load_probes(_corpus(tmp_path))

    (top,) = first.response_llm_judge
    (in_outcome,) = second.any_of[0].response_llm_judge
    for spec in (top, in_outcome):
        assert spec.id == "names-a-person"
        assert spec.question == "Does `reply` name a person?"
    assert top.expected is True
    assert in_outcome.expected is False


def test_a_yes_no_reference_states_its_expected(tmp_path: Path):
    """No default: some questions only make sense expected false, and a probe
    that forgot would pass exactly the replies it should fail."""
    with pytest.raises(ValueError, match="needs `expected"):
        load_probes(_corpus(tmp_path, probes=_one("ref: names-a-person")))


_CHOICE = """- id: which-door
  type: choice
  question: Which door did `reply` open?
  options: {note: a note, brief: a brief}
"""


def test_a_reference_carries_a_choice_questions_passing_options(tmp_path: Path):
    """For a choice question, what the probe expects is its `pass_on`."""
    probes = _one("{ref: which-door, pass_on: [note]}")
    (probe,) = load_probes(_corpus(tmp_path, probes=probes, shared=_CHOICE))
    (spec,) = probe.response_llm_judge
    assert spec.options == {"note": "a note", "brief": "a brief"}
    assert spec.pass_on == ["note"]


def test_a_reference_to_no_question_is_refused(tmp_path: Path):
    """Otherwise the probe would run without the question and report green."""
    with pytest.raises(ValueError, match="names no judge question"):
        load_probes(_corpus(tmp_path, probes=_one("ref: names-a-place")))


def test_a_reference_takes_only_expected(tmp_path: Path):
    """Anything else would change the question for one probe: one id, two meanings."""
    with pytest.raises(ValueError, match="takes only `expected` or `pass_on`"):
        load_probes(_corpus(tmp_path, probes=_one("{ref: names-a-person, jev: true}")))


def test_a_question_written_inline_is_refused(tmp_path: Path):
    inline = '{id: names-anyone, question: "Does `reply` name anyone?"}'
    with pytest.raises(ValueError, match="judge_questions"):
        load_probes(_corpus(tmp_path, probes=_one(inline)))


def test_a_question_definition_carries_no_expected(tmp_path: Path):
    """The expectation is the probe's; in the definition it would be a default
    every probe silently inherits."""
    with pytest.raises(ValueError, match="expected"):
        load_probes(_corpus(tmp_path, shared=_SHARED + "  expected: true\n"))


def test_a_choice_definition_carries_no_pass_on(tmp_path: Path):
    """A choice's passing options are the probe's expectation, like `expected`."""
    with pytest.raises(ValueError, match="pass_on"):
        load_probes(
            _corpus(
                tmp_path,
                probes=_one("{ref: which-door, pass_on: [note]}"),
                shared=_CHOICE + "  pass_on: [note]\n",
            )
        )


def test_a_question_id_is_defined_once(tmp_path: Path):
    with pytest.raises(ValueError, match="defined twice"):
        load_probes(_corpus(tmp_path, shared=_SHARED + _SHARED))


def test_a_question_no_probe_lists_is_refused(tmp_path: Path):
    """A question left behind by a deleted or renamed probe would read as live."""
    unused = "- id: names-a-place\n  question: Does `reply` name a place?\n"
    with pytest.raises(ValueError, match="names-a-place.*no probe"):
        load_probes(_corpus(tmp_path, shared=_SHARED + unused))


def test_a_bad_reference_names_the_file_and_probe(tmp_path: Path):
    with pytest.raises(ValueError, match=r"a\.yaml: probe 'only'"):
        load_probes(_corpus(tmp_path, probes=_one("ref: names-a-place")))
