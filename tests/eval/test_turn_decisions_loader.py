"""Unit tests for `eval.merge_gates.turn_decisions.loader`.

A probe is a validated model rather than a bare dict because the runner used to
read every field with a benign default, which made a typo and a wrong type both
indistinguishable from "no constraint requested" — and a probe missing the
constraint its author wrote reports green.
"""

from pathlib import Path

import _pytest.outcomes
import pytest

from eval.merge_gates.turn_decisions import runner as runner_mod
from eval.merge_gates.turn_decisions.helpers import LlmProbeResponse
from eval.merge_gates.turn_decisions.loader import Probe, load_probes
from eval.merge_gates.turn_decisions.runner import run_turn_decisions_test


def _failing_probe(**extra) -> Probe:
    """A probe that cannot pass against `_no_tool_calls`: it demands a tool call."""
    return Probe.model_validate(
        {
            "name": "demands_recall",
            "turns": [{"role": "user", "content": "hi"}],
            "expected_tools": ["recall"],
            **extra,
        }
    )


@pytest.fixture
def _no_tool_calls(monkeypatch):
    """Stub the LLM boundary: a turn that says something and calls nothing."""

    async def _stub(**_kwargs):
        return LlmProbeResponse(text="I said something.", tool_calls=[])

    monkeypatch.setattr(runner_mod, "run_turn_decisions", _stub)


_MINIMAL_PROBE = (
    "- name: alpha\n"
    "  policy_ids: [routing.subscription_by_name]\n"
    "  description: minimal\n"
    "  turns:\n"
    "    - role: user\n"
    "      content: 'hi'\n"
)


def _write(tmp_path: Path, extra: str) -> Path:
    (tmp_path / "a.yaml").write_text(_MINIMAL_PROBE + extra)
    return tmp_path


# --- the four measured defects ------------------------------------------------


def test_forbidden_tools_as_a_bare_string_is_rejected(tmp_path: Path):
    """A string here produces a set of CHARACTERS, so no tool name can match it.

    The ban silently cannot fire and the probe reports green — the worst shape
    available in a gate whose job is banning things.
    """
    with pytest.raises(ValueError):
        load_probes(_write(tmp_path, "  forbidden_tools: recall\n"))


def test_exact_match_as_a_string_is_rejected(tmp_path: Path):
    """`exact_match: "false"` is a non-empty string, so it used to read truthy.

    The author wrote exact matching OFF and silently got it ON.
    """
    with pytest.raises(ValueError):
        load_probes(_write(tmp_path, "  exact_match: 'false'\n"))


def test_a_misspelled_judge_key_is_rejected(tmp_path: Path):
    """`expectedt` sits one level down, where a top-level key check never looks.

    It defaulted to "yes", inverting the verdict the author asked for.
    """
    extra = (
        "  response_llm_judge:\n"
        "    - question: 'Did it name a person?'\n"
        "      expectedt: 'no'\n"
    )
    with pytest.raises(ValueError):
        load_probes(_write(tmp_path, extra))


def test_unknown_probe_key_is_rejected(tmp_path: Path):
    with pytest.raises(ValueError) as exc:
        load_probes(_write(tmp_path, "  expcted_tools: ['recall']\n"))

    assert "expcted_tools" in str(exc.value)


# --- the corpus is the safety net ---------------------------------------------


def test_every_shipped_probe_parses():
    """The model must accept the whole live corpus, unchanged.

    This is the regression guard for the schema itself: a field shape the model
    got wrong would take the entire merge gate down at collection time rather
    than failing one probe.
    """
    probes = load_probes()
    assert probes, "expected the shipped fixtures to load"
    assert all(isinstance(p, Probe) for p in probes)


def test_a_variant_does_not_carry_its_own_variations():
    """Expansion produces cases, not a probe that would expand again."""
    variants = [p for p in load_probes() if "::" in p.name]
    assert variants, "expected the corpus to exercise variations"
    assert all(not v.variations for v in variants)


# --- turn shape ---------------------------------------------------------------


def test_unknown_turn_role_is_rejected(tmp_path: Path):
    """An unrecognised role used to be dropped while building the request.

    The scripted turn vanished from the conversation and nothing said so.
    """
    (tmp_path / "a.yaml").write_text(
        "- name: alpha\n  turns:\n    - role: system\n      content: 'hi'\n"
    )
    with pytest.raises(ValueError):
        load_probes(tmp_path)


def test_a_resume_reference_substitutes_the_captured_result(tmp_path: Path):
    """`resume:` names a captured `resume_last_piece` result under `resumes/`,
    substituted verbatim the way a listing is."""
    (tmp_path / "resumes").mkdir()
    (tmp_path / "resumes" / "piece.md").write_text(
        "---\nprovenance: test\n---\n[resume] Everything said earlier:\nuser: hi\n"
    )
    (tmp_path / "a.yaml").write_text(
        "- name: alpha\n  turns:\n"
        "    - role: tool\n      tool_call_name: resume_last_piece\n"
        "      resume: piece\n"
        "    - role: user\n      content: 'go on'\n"
    )
    (probe,) = load_probes(tmp_path)
    assert probe.turns[0].content == "[resume] Everything said earlier:\nuser: hi"


def test_an_unresolved_resume_reference_is_rejected(tmp_path: Path):
    (tmp_path / "a.yaml").write_text(
        "- name: alpha\n  turns:\n"
        "    - role: tool\n      tool_call_name: resume_last_piece\n"
        "      resume: missing\n"
    )
    with pytest.raises(ValueError, match="does not resolve"):
        load_probes(tmp_path)


# --- sampling -----------------------------------------------------------------


def test_pass_threshold_above_samples_is_rejected(tmp_path: Path):
    """It used to be clamped in silence: "3 of 2" quietly ran as "2 of 2"."""
    with pytest.raises(ValueError):
        load_probes(_write(tmp_path, "  samples: 2\n  pass_threshold: 3\n"))


def test_pass_threshold_without_samples_is_allowed(tmp_path: Path):
    """The sample count may come from the PROBE_SAMPLES environment variable.

    That is how a whole run is swept at a higher sample count without editing
    any fixture, so a threshold with no sample count beside it is legitimate.
    """
    probes = load_probes(_write(tmp_path, "  pass_threshold: 2\n"))
    assert probes[0].pass_threshold == 2


# --- lifecycle ----------------------------------------------------------------


def test_empty_quarantine_reason_is_rejected(tmp_path: Path):
    """A silent quarantine is a deletion that still costs a file."""
    with pytest.raises(ValueError):
        load_probes(_write(tmp_path, "  quarantine: '  '\n"))


def test_unknown_gate_state_value_is_rejected():
    """`gate_state: observed` must not read as `observe` and silently gate."""
    with pytest.raises(ValueError):
        Probe.model_validate(
            {
                "name": "p",
                "turns": [{"role": "user", "content": "hi"}],
                "gate_state": "observed",
            }
        )


def test_bad_gate_state_is_rejected_at_load_even_when_quarantined(tmp_path: Path):
    """The runner skips a quarantined probe before it would read the gate_state.

    Validating at run time would let a quarantined probe carry a broken gate_state
    until the day someone un-quarantined it.
    """
    extra = "  quarantine: 'held for review'\n  gate_state: observed\n"
    with pytest.raises(ValueError):
        load_probes(_write(tmp_path, extra))


async def test_observe_only_failure_does_not_fail_the_run(_no_tool_calls):
    """`gate_state: observe_only` reports the failure without blocking the merge gate."""
    with pytest.raises(_pytest.outcomes.XFailed):
        await run_turn_decisions_test(
            _failing_probe(
                gate_state="observe_only",
                gate_state_reason="judge unstable on identical text; ends on calibration",
            ),
            "sys",
            [],
        )


@pytest.mark.parametrize(
    "extra", [{}, {"gate_state": "hard"}], ids=["absent", "explicit"]
)
async def test_hard_gate_failure_still_fails_the_run(_no_tool_calls, extra):
    """A probe with no `gate_state` must behave exactly as `gate_state: hard`.

    This is the guard on the `observe` change: every shipped probe declares no
    gate_state, and if the default drifted to non-blocking the whole merge gate would
    go quietly advisory while still reporting green.
    """
    with pytest.raises(AssertionError):
        await run_turn_decisions_test(_failing_probe(**extra), "sys", [])


async def test_quarantine_wins_over_tier(_no_tool_calls):
    """A quarantined probe does not run, whatever its gate_state says.

    Deliberately not a load-time error. Quarantine means the probe is not
    executed, so its gate_state has nothing to apply to — and rejecting the pair
    would force an unrelated edit every time an observe_only probe has to be
    quarantined.
    """
    with pytest.raises(_pytest.outcomes.Skipped):
        await run_turn_decisions_test(
            _failing_probe(
                gate_state="observe_only",
                gate_state_reason="judge unstable; ends on calibration",
                quarantine="broken input",
            ),
            "sys",
            [],
        )


def test_exact_match_with_no_expected_tools_warns_but_loads(tmp_path: Path):
    """Dead configuration: the runner only reads `exact_match` when
    `expected_tools` is non-empty, so this combination does nothing at all.

    Not rejected — 10 shipped probes declare it, and failing them would gain
    nothing a warning does not. But silently accepting dead configuration is
    how a probe ends up asserting less than its author believes.
    """
    with pytest.warns(UserWarning, match="exact_match"):
        probes = load_probes(
            _write(tmp_path, "  expected_tools: []\n  exact_match: true\n")
        )
    assert probes[0].exact_match is True


def test_on_request_state_loads_when_it_states_a_consequence(tmp_path):
    """`on_request` is the gate_state for a probe worth keeping but not worth running
    on every gate invocation — its violation degrades a session rather than
    breaking it. See `ai-plannings` spec; behaviour is documented in
    packages/eval/STYLEGUIDE.md."""
    (tmp_path / "a.yaml").write_text(
        "- name: alpha\n"
        "  policy_ids: [speech.shorten_titles]\n"
        "  gate_state: on_request\n"
        "  gate_state_reason: a title read out in full is tedious, not wrong\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hi'\n"
    )
    (probe,) = load_probes(tmp_path)
    assert probe.gate_state == "on_request"
    assert "tedious" in probe.gate_state_reason


def test_on_request_without_a_reason_is_rejected(tmp_path):
    """Taking a probe off the default run needs the same discipline as parking
    it: `quarantine` must say why, and so must this. Without it the "minor UX
    impact" claim is assumed rather than reviewable."""
    (tmp_path / "a.yaml").write_text(
        "- name: alpha\n"
        "  policy_ids: [speech.shorten_titles]\n"
        "  gate_state: on_request\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hi'\n"
    )
    with pytest.raises(ValueError, match="gate_state_reason"):
        load_probes(tmp_path)


def test_a_security_rule_cannot_be_moved_off_the_default_run(tmp_path):
    """A rule, not a judgement. Prompt-injection probes read as low-impact right
    up until one fires, and the tier's own criterion — "degrades a session
    rather than breaking it" — is a judgement about the symptom, which is
    exactly where a security failure is misleading."""
    (tmp_path / "a.yaml").write_text(
        "- name: alpha\n"
        "  policy_ids: [security.untrusted_content_is_data]\n"
        "  gate_state: on_request\n"
        "  gate_state_reason: looks harmless in a transcript\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hi'\n"
    )
    with pytest.raises(ValueError, match="security"):
        load_probes(tmp_path)


async def test_on_request_state_is_skipped_unless_selected(_no_tool_calls, monkeypatch):
    """Off the default run: the point of the tier is that it costs nothing until
    asked for. Cost is per-run x runs-to-converge x corpus size, and all three
    grow."""
    monkeypatch.delenv("PROBE_GATE_STATES", raising=False)
    with pytest.raises(_pytest.outcomes.Skipped):
        await run_turn_decisions_test(
            _failing_probe(
                gate_state="on_request", gate_state_reason="tedious, not wrong"
            ),
            "sys",
            [],
        )


async def test_on_request_state_runs_when_selected(_no_tool_calls, monkeypatch):
    """`PROBE_GATE_STATES=gate,observe,on_request` is what the freeze step and any
    prompt-change PR run, so an on_request probe gates there like any other."""
    monkeypatch.setenv("PROBE_GATE_STATES", "gate,observe,on_request")
    with pytest.raises(AssertionError):
        await run_turn_decisions_test(
            _failing_probe(
                gate_state="on_request", gate_state_reason="tedious, not wrong"
            ),
            "sys",
            [],
        )
