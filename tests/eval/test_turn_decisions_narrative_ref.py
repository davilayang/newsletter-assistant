"""A turn may name a captured narrative instead of inlining it.

The files under `fixtures/narratives/` are real narrative rows rendered by
production's own renderer. A probe references one; the loader composes the turn
content through the same writer production uses, so a fixture cannot drift onto
a shape production never emits.
"""

from pathlib import Path

import pytest

from eval.merge_gates.turn_decisions.loader import load_probes

_SNAPSHOT = """---
content_id: kp_queue::demo-item
title: A Demo Item
source: queue.db extraction_calls id=999, prompt_label narrative_v3
captured: 2026-09-03
---
Core idea:
Something specific.
"""

_PROBE = """- name: uses_a_captured_extraction
  turns:
    - role: tool
      tool_call_name: fetch_user_content
      narrative: demo-item
    - role: user
      content: "tell me more"
  expected_tools: ["ask_about_content"]
"""


def _corpus(
    tmp_path: Path, probe: str = _PROBE, snapshot: str | None = _SNAPSHOT
) -> Path:
    (tmp_path / "a.yaml").write_text(probe)
    if snapshot is not None:
        (tmp_path / "narratives").mkdir(exist_ok=True)
        (tmp_path / "narratives" / "demo-item.md").write_text(snapshot)
    return tmp_path


def test_reference_composes_productions_tool_result(tmp_path: Path):
    probe = load_probes(_corpus(tmp_path))[0]
    tool_turn = probe.turns[0]
    assert tool_turn.content == (
        "[content_id: kp_queue::demo-item]\n\n"
        "<extraction>\nCore idea:\nSomething specific.\n</extraction>"
    )


def test_unresolvable_reference_is_a_parse_error(tmp_path: Path):
    """Otherwise the probe runs with an empty context and reports green."""
    with pytest.raises(ValueError, match="demo-item"):
        load_probes(_corpus(tmp_path, snapshot=None))


_MISMATCH = """- name: pins_the_wrong_article
  turns:
    - role: tool
      tool_call_name: fetch_user_content
      narrative: demo-item
    - role: user
      content: "tell me more"
  expected_tools: ["ask_about_content"]
  expected_tool_arguments:
    ask_about_content:
      content_id: "kp_queue::a-different-item"
"""


def test_pinned_content_id_must_match_the_referenced_snapshot(tmp_path: Path):
    """A wrong content_id makes the tool answer confidently from another
    article, and the answer reads correct — so nothing downstream notices."""
    with pytest.raises(ValueError, match="a-different-item"):
        load_probes(_corpus(tmp_path, probe=_MISMATCH))


# Judge criteria draw their examples from this narrative. A probe that fetched it
# would let a judge match an example against the reply it is judging.
_CRITERIA_ONLY_NARRATIVE = "architect-interview"


def test_no_probe_fetches_the_narrative_criteria_examples_come_from():
    fetching = [
        probe.name
        for probe in load_probes()
        if any(
            getattr(t, "narrative", None) == _CRITERIA_ONLY_NARRATIVE
            for t in probe.turns
        )
    ]
    assert fetching == []
