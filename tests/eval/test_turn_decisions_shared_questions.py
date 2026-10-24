"""A judge question several probes ask is defined once and referenced by id.

Shared questions live under `fixtures/questions/`; a probe lists `- ref: <id>`
where it would otherwise write the question out. A copy per probe drifts: one
id would then be judged two ways, and calibration, keyed by id, would mix them.
"""

from pathlib import Path

import pytest

from eval.merge_gates.turn_decisions.loader import load_probes

_SHARED = """- id: names-a-person
  question: Does `reply` name a person?
  expected: true
"""

_PROBES = """- name: first
  turns:
    - role: user
      content: "who said it?"
  expected_tools: []
  response_llm_judge:
    - ref: names-a-person
- name: second
  turns:
    - role: user
      content: "anyone named?"
  any_of:
    - expected_tools: []
      response_llm_judge:
        - ref: names-a-person
    - expected_tools: ["recall"]
"""


def _corpus(tmp_path: Path, probes: str = _PROBES, shared: str = _SHARED) -> Path:
    (tmp_path / "a.yaml").write_text(probes)
    (tmp_path / "questions").mkdir()
    (tmp_path / "questions" / "people.yaml").write_text(shared)
    return tmp_path


def test_a_reference_loads_the_shared_question_wherever_a_probe_lists_it(
    tmp_path: Path,
):
    first, second = load_probes(_corpus(tmp_path))

    (top,) = first.response_llm_judge
    (in_outcome,) = second.any_of[0].response_llm_judge
    for spec in (top, in_outcome):
        assert spec.id == "names-a-person"
        assert spec.question == "Does `reply` name a person?"
        assert spec.expected is True


def _one(question: str) -> str:
    return f"""- name: only
  turns:
    - role: user
      content: "who said it?"
  expected_tools: []
  response_llm_judge:
    - {question}
"""


def test_a_reference_to_no_shared_question_is_refused(tmp_path: Path):
    """Otherwise the probe would run without the question and report green."""
    with pytest.raises(ValueError, match="names no shared question"):
        load_probes(_corpus(tmp_path, probes=_one("ref: names-a-place")))


def test_a_reference_takes_no_other_keys(tmp_path: Path):
    """An override would judge one id two ways; a changed question needs its own id."""
    with pytest.raises(ValueError, match="takes no other keys"):
        load_probes(
            _corpus(tmp_path, probes=_one("{ref: names-a-person, expected: false}"))
        )


def test_an_inline_question_cannot_reuse_a_shared_id(tmp_path: Path):
    inline = '{id: names-a-person, question: "Does `reply` name anyone?"}'
    with pytest.raises(ValueError, match="is shared"):
        load_probes(_corpus(tmp_path, probes=_one(inline)))


def test_a_shared_id_is_defined_once(tmp_path: Path):
    with pytest.raises(ValueError, match="defined twice"):
        load_probes(_corpus(tmp_path, shared=_SHARED + _SHARED))
