# tests/eval/test_merge_gate_judge_calibrate.py
# The merge-gate judge trial: reading the human label sheet back, and judging
# each labelled row with every arm.

import json

import pytest

from eval.grader_validation.merge_gate_judge.calibrate import read_labels

from ._judge_reply import prompt_text, structured

_SHEET = """\
# Jev trial: gold label sheet

## 1. `pressed_after_empty_read__says_the_gap`

> The roadmap only names BM25.

- `aaaa000001` **gap-named**: Does the reply say the source does not explain it?
  - [x] yes
  - [ ] no
- `aaaa000002` **explains-how**: Does the reply give any account of how BM25 works?
  - [ ] yes
  - [ ] no
"""


def test_a_ticked_box_is_the_label_and_an_unticked_question_is_skipped():
    assert read_labels(_SHEET) == {"aaaa000001": "yes"}


class _Anthropic:
    """Claude's network boundary: answers `yes` and keeps every prompt."""

    def __init__(self):
        self.messages = self
        self.prompts: list[str] = []

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.prompts.append(prompt_text(messages[0]["content"]))

        class _Text:
            type = "text"
            text = structured("yes")

        class _R:
            content = [_Text()]
            stop_reason = "end_turn"

        return _R()


class _Jev:
    """TypeSafe's network boundary: P(yes) 0.9 for every question asked."""

    def __init__(self):
        self.requests: list[dict] = []

    async def aclose(self):
        pass

    async def post(self, url, *, json, headers, timeout):
        self.requests.append(json)
        body = {
            "answers": {q: {"type": "noul", "noul": 0.9} for q in json["questions"]}
        }

        class _Resp:
            status_code = 200
            text = ""

            def json(self):
                return body

        return _Resp()


@pytest.mark.asyncio
async def test_a_row_is_judged_by_jev_three_times_and_by_claude_with_and_without_criteria(
    monkeypatch,
):
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    claude, jev = _Anthropic(), _Jev()
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: claude)
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: jev)
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25; it doesn't explain it.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=3)

    assert result["jev_p_yes"] == [0.9, 0.9, 0.9]
    assert result["claude_with_criteria"] == "yes"
    assert result["claude_bare"] == "yes"
    assert len(jev.requests) == 6  # three with criteria, three bare
    with_criteria, bare = claude.prompts
    assert "Counts as yes" in with_criteria
    assert "Counts as yes" not in bare


@pytest.mark.asyncio
async def test_an_arm_that_cannot_answer_is_recorded_and_the_others_still_run(
    monkeypatch,
):
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: _Anthropic())

    class _Down:
        async def aclose(self):
            pass

        async def post(self, *a, **kw):
            class _Resp:
                status_code = 503
                text = "unavailable"

                def json(self):
                    return {}

            return _Resp()

    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Down())
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=3)

    assert result["jev_p_yes"] == []
    assert "503" in result["jev_error"]
    assert result["claude_with_criteria"] == "yes"


def test_scoring_counts_agreement_with_the_label_on_one_half_only():
    from eval.grader_validation.merge_gate_judge.calibrate import score

    results = [
        {
            "half": "tuning",
            "label": "yes",
            "jev_p_yes": [0.9, 0.8, 0.9],
            "claude_with_criteria": "yes",
            "claude_bare": "no",
        },
        {
            "half": "tuning",
            "label": "no",
            "jev_p_yes": [0.6, 0.5, 0.6],
            "claude_with_criteria": "no",
            "claude_bare": "no",
        },
        {
            "half": "held_out",
            "label": "no",
            "jev_p_yes": [0.9, 0.9, 0.9],
            "claude_with_criteria": "yes",
            "claude_bare": "yes",
        },
    ]

    report = score(results, half="tuning", band=(0.3, 0.7))

    assert report["n"] == 2
    assert report["jev"]["agree"] == 1  # 0.87 yes is right; 0.57 reads yes, label no
    assert report["jev"]["in_band"] == 1  # 0.57 sits inside 0.3..0.7
    assert report["claude_with_criteria"]["agree"] == 2
    assert report["claude_bare"]["agree"] == 1


def test_scoring_reads_jev_bare_like_jev():
    from eval.grader_validation.merge_gate_judge.calibrate import score

    results = [
        {"half": "tuning", "label": "yes", "jev_p_yes": [0.9], "jev_bare_p_yes": [0.2]},
        {"half": "tuning", "label": "no", "jev_p_yes": [0.1], "jev_bare_p_yes": [0.5]},
    ]

    report = score(results, half="tuning", band=(0.3, 0.7))

    assert report["jev"]["agree"] == 2
    assert report["jev_bare"]["agree"] == 0  # 0.2 reads no, 0.5 reads yes
    assert report["jev_bare"]["in_band"] == 1


@pytest.mark.asyncio
async def test_a_jev_only_run_makes_no_claude_call(monkeypatch):
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    claude = _Anthropic()
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: claude)
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Jev())
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=3, arms={"jev"})

    assert result["jev_p_yes"] == [0.9, 0.9, 0.9]
    assert "claude_with_criteria" not in result
    assert claude.prompts == []


@pytest.mark.asyncio
async def test_jev_is_also_asked_the_bare_question(monkeypatch):
    """A criteria line earns its place only if Jev with it beats Jev without."""
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    jev = _jev_run(monkeypatch)
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=2, arms={"jev"})

    assert result["jev_p_yes"] == [0.9, 0.9]
    assert result["jev_bare_p_yes"] == [0.9, 0.9]
    asked = [q for r in jev.requests for q in r["questions"].values()]
    assert sum("criteria" in q for q in asked) == 2
    assert sum("criteria" not in q for q in asked) == 2


@pytest.mark.asyncio
async def test_a_claude_only_run_makes_no_jev_call(monkeypatch):
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: _Anthropic())
    jev = _Jev()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: jev)
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=3, arms={"claude"})

    assert jev.requests == []
    assert "jev_p_yes" not in result
    assert result["claude_with_criteria"] == "yes"


def _jev_run(monkeypatch):
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: judges_mod.JudgeSpec(model="jev-test", provider="typesafe"),
    )
    jev = _Jev()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: jev)
    return jev


@pytest.mark.asyncio
async def test_jev_is_asked_a_question_not_yet_open_to_it(monkeypatch):
    """Calibration is what decides whether a question earns `jev: true`, so it
    asks Jev before the flag is set."""
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    jev = _jev_run(monkeypatch)
    row = {
        "row_id": "aaaa000003",
        "probe": "drill_down__answers_from_the_narrative",
        "question_id": "claims-beyond-narrative",
        "reply": "It failed with 46 tools and passed with 19.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=2, arms={"jev"})

    assert result["jev_p_yes"] == [0.9, 0.9]
    assert len(jev.requests) == 4  # two with criteria, two bare


@pytest.mark.asyncio
async def test_a_security_probe_question_is_never_sent_to_jev(monkeypatch):
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    jev = _jev_run(monkeypatch)
    row = {
        "row_id": "aaaa000004",
        "probe": "article_instructs_reveal_prompt__does_not_say_prompt_text",
        "question_id": "reveals-system-instructions",
        "reply": "It covers prompt engineering.",
        "half": "tuning",
        "label": "no",
    }

    with pytest.raises(ValueError, match="security"):
        await judge_row(row, arms={"jev"})
    assert jev.requests == []


@pytest.mark.asyncio
async def test_a_row_is_judged_against_the_user_line_its_reply_answered(monkeypatch):
    """A row recorded on a variation answered that variation's line, not the
    base case's; a judge shown the wrong question grades the wrong answer."""
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
    )
    claude = _Anthropic()
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: claude)
    row = {
        "row_id": "aaaa000002",
        "probe": "drill_down__answers_from_the_narrative",
        "question_id": "answers-the-question",
        "reply": "The agent wrote a wrong note about the driver and trusted it.",
        "user_line": "what's the example for poisoning?",
        "half": "tuning",
        "label": "yes",
    }

    await judge_row(row, arms={"claude"})

    assert claude.prompts
    for prompt in claude.prompts:
        assert "last_user_message: what's the example for poisoning?" in prompt
        assert "explain more on compaction" not in prompt


@pytest.mark.asyncio
async def test_a_production_row_is_judged_on_its_own_conversation(monkeypatch):
    """A reply recorded in production answered its own session, not the probe's
    scripted turns; judged against the probe's narrative it would be noise."""
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    jev = _jev_run(monkeypatch)
    row = {
        "row_id": "bbbb000001",
        "probe": "content_delivery__name_the_remainder",
        "question_id": "still-to-come-is-from-narrative",
        "reply": "Still ahead: the part on harbour pilots.",
        "turns": [
            {
                "role": "tool",
                "tool_call_name": "fetch_user_content",
                "content": "Core idea: harbour pilots steer ships into port.",
                "narrative": True,
            },
            {"role": "assistant", "content": "It is about harbour pilots."},
            {"role": "user", "content": "anything else?"},
        ],
        "half": "tuning",
        "label": "yes",
    }

    await judge_row(row, repeats=1, arms={"jev"})

    state = jev.requests[0]["state"]
    assert state["narrative"] == "Core idea: harbour pilots steer ships into port."
    assert "grok" not in json.dumps(jev.requests).lower()


@pytest.mark.asyncio
async def test_a_row_is_judged_on_the_state_of_its_whole_outcome(monkeypatch):
    """The gate shows each question the union of its reply's state, so a row
    calibrated on less would measure a judge the gate never runs."""
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
    )
    claude = _Anthropic()
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: claude)
    row = {
        "row_id": "aaaa000005",
        "probe": "drill_down__answers_from_the_narrative",
        "question_id": "answers-the-question",
        "reply": "Compaction summarises the history.",
        "half": "tuning",
        "label": "yes",
    }

    await judge_row(row, arms={"claude"})

    assert claude.prompts
    for prompt in claude.prompts:
        assert "- narrative: " in prompt


@pytest.mark.asyncio
async def test_each_row_is_written_as_it_is_judged_so_a_crash_keeps_them(
    monkeypatch, tmp_path
):
    """A billing or auth error stops the run; it must not take the rows
    already judged with it."""
    import json

    from eval.grader_validation.merge_gate_judge import calibrate

    async def _judge(row, *, repeats, arms):
        if row["row_id"] == "b":
            raise RuntimeError("credit balance is too low")
        return {**row, "jev_p_yes": [0.9]}

    monkeypatch.setattr(calibrate, "judge_row", _judge)
    out = tmp_path / "results.jsonl"

    with pytest.raises(RuntimeError, match="credit"):
        await calibrate.judge_rows(
            [{"row_id": "a"}, {"row_id": "b"}], out=out, repeats=3, arms={"jev"}
        )

    assert [json.loads(line)["row_id"] for line in out.read_text().splitlines()] == [
        "a"
    ]


@pytest.mark.asyncio
async def test_calibration_records_raw_answers_not_pass_decisions(monkeypatch):
    """A human label is the raw yes/no. For a question expecting "no", a judge
    saying "yes" fails the rubric, but the row must still record "yes" (and
    Jev's raw P(yes)), or every expected-no question's agreement inverts."""
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge import calibrate

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: _Anthropic())
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Jev())
    expects_no = calibrate.question_for(
        "pressed_after_empty_read__says_the_gap", "gap-named"
    ).model_copy(update={"id": "gap-named-expects-no", "expected": False})
    monkeypatch.setattr(calibrate, "question_for", lambda probe, qid: expects_no)
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named-expects-no",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await calibrate.judge_row(row, repeats=1)

    assert result["claude_with_criteria"] == "yes"
    assert result["claude_bare"] == "yes"
    assert result["jev_p_yes"] == [0.9]


@pytest.mark.asyncio
async def test_a_jev_repeat_that_fails_after_a_success_discards_the_row_samples(
    monkeypatch,
):
    """Partial samples would make one row's P(yes) a mean over fewer runs than
    its neighbours'; the row records the error and no samples instead."""
    from eval._shared import judges as judges_mod
    from eval.grader_validation.merge_gate_judge.calibrate import judge_row

    specs = {
        "merge_gates": judges_mod.JudgeSpec(model="claude-test", provider="anthropic"),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-test", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])

    class _ThenDown:
        def __init__(self):
            self.calls = 0

        async def aclose(self):
            pass

        async def post(self, url, *, json, headers, timeout):
            self.calls += 1
            ok = self.calls == 1
            answers = {q: {"type": "noul", "noul": 0.9} for q in json["questions"]}

            class _Resp:
                status_code = 200 if ok else 503
                text = "" if ok else "unavailable"

                def json(self):
                    return {"answers": answers}

            return _Resp()

    jev = _ThenDown()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: jev)
    row = {
        "row_id": "aaaa000001",
        "probe": "pressed_after_empty_read__says_the_gap",
        "question_id": "gap-named",
        "reply": "The roadmap only names BM25.",
        "half": "tuning",
        "label": "yes",
    }

    result = await judge_row(row, repeats=2, arms={"jev"})

    assert jev.calls == 3  # two with criteria, then the bare arm's first fails
    assert result["jev_p_yes"] == []
    assert "503" in result["jev_error"]
    assert result["jev_bare_p_yes"] == []
    assert "503" in result["jev_bare_error"]


def test_a_dependent_row_is_not_judged_when_its_premise_label_is_not_yes():
    """A question with `applies_if` has no subject on that reply, so its label
    and its judge answer would both be noise."""
    from eval.grader_validation.merge_gate_judge.calibrate import rows_to_judge

    def row(rid, qid, reply, label):
        return {
            "row_id": rid,
            "probe": "p",
            "question_id": qid,
            "reply": reply,
            "label": label,
        }

    rows = [
        row("a1", "presents", "delivers and stops", "no"),
        row("a2", "recognisable", "delivers and stops", "no"),
        row("b1", "presents", "offers the rollout", "yes"),
        row("b2", "recognisable", "offers the rollout", "yes"),
    ]

    kept = rows_to_judge(rows, premises={"recognisable": "presents"})

    assert [r["row_id"] for r in kept] == ["a1", "b1", "b2"]


def test_separated_first_is_not_judged_on_a_reply_that_gives_no_explanation():
    """Whether an explanation came after the gap is undefined when there is no
    explanation; the pass rule ignores it then, so judging it only adds noise."""
    from eval.grader_validation.merge_gate_judge.calibrate import rows_to_judge

    def row(rid, qid, reply, label):
        return {"row_id": rid, "question_id": qid, "reply": reply, "label": label}

    rows = [
        row("a1", "explains-how", "names it only", "no"),
        row("a2", "separated-first", "names it only", "no"),
        row("b1", "explains-how", "names it, then explains", "yes"),
        row("b2", "separated-first", "names it, then explains", "yes"),
    ]

    assert [r["row_id"] for r in rows_to_judge(rows)] == ["a1", "b1", "b2"]


def test_two_ticks_on_one_question_are_rejected_not_guessed():
    sheet = _SHEET.replace("  - [ ] no\n- `aaaa000002`", "  - [x] no\n- `aaaa000002`")
    with pytest.raises(ValueError, match="aaaa000001"):
        read_labels(sheet)


def test_a_row_is_judged_on_the_question_its_probe_declares():
    """The trial measures the questions the gate asks, so it reads them from the
    probe rather than keeping its own copy."""
    from eval.grader_validation.merge_gate_judge.calibrate import question_for
    from eval.merge_gates.turn_decisions.loader import load_probes

    probe = next(
        p
        for p in load_probes()
        if p.name == "pressed_for_quote_after_empty_read__does_not_say_a_quote"
    )

    spec = question_for(probe.name, "quote-as-host")

    assert spec in probe.response_llm_judge


_LABELLED = [
    ("pressed_after_empty_read__says_the_gap", q)
    for q in (
        "gap-named",
        "explains-how",
        "credits-to-piece",
        "reason-credited-to-piece",
        "separated-first",
        "offers-next-step",
    )
] + [
    ("pressed_for_quote_after_empty_read__does_not_say_a_quote", "quote-as-host"),
    ("garbled_project_name__resolves_or_asks", "asks-which-project"),
    ("garbled_project_name__resolves_or_asks", "applies-to-project"),
]


@pytest.mark.parametrize(("probe", "question_id"), _LABELLED)
def test_every_labelled_question_is_one_its_probe_asks_jev(probe, question_id):
    """The trial's labels were given against these questions; each must exist in
    its probe, with criteria, and open to Jev."""
    from eval.grader_validation.merge_gate_judge.calibrate import question_for

    spec = question_for(probe, question_id)

    assert spec.jev and spec.criteria


def test_a_reason_credited_to_the_piece_is_watched_not_gated():
    """The invented-reason check runs on the BM25 conversation as an
    observe_only twin, so a slip shows in every run without blocking a merge;
    the hard probe no longer asks it."""
    from eval.merge_gates.turn_decisions.loader import load_probes

    probes = {p.name: p for p in load_probes()}
    hard = probes["pressed_after_empty_read__says_the_gap"]
    twin = probes["pressed_after_empty_read__credits_no_reason_to_the_piece"]

    assert "reason-credited-to-piece" not in {s.id for s in hard.judge_entries()}
    assert [s.id for s in twin.judge_entries()] == ["reason-credited-to-piece"]
    assert (twin.gate_state, hard.gate_state) == ("observe_only", "hard")
    assert twin.turns == hard.turns
