"""Judge registry — one declared judge per eval category, with an
independence guard so a judge can never be the model it is grading."""

import json

import pytest

from eval._shared.judges import JudgeSpec, resolve_judge

from ._judge_reply import structured


def test_resolve_judge_returns_the_model_declared_for_the_role(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    spec = resolve_judge("merge_gates")
    assert spec.model == "claude-sonnet-5"


def test_resolve_judge_refuses_a_judge_that_is_the_subject(monkeypatch):
    """A model must not grade its own output — it favours it."""
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "gpt-5.6-luna")  # == primary in models.yaml
    with pytest.raises(ValueError, match="grade its own"):
        resolve_judge("merge_gates")


def test_eval_judge_model_overrides_the_declared_judge(monkeypatch):
    """The override is EVAL_JUDGE_MODEL, not EVAL_MODEL — the latter names the
    subject/credentials and is normally the production model, so overloading it
    would collide with the subject on every run."""
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "qwen3.5:cloud")
    assert resolve_judge("merge_gates").model == "qwen3.5:cloud"


def test_unknown_role_names_itself(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    with pytest.raises(ValueError, match="no judge declared for role 'nope'"):
        resolve_judge("nope")


class _FakeOpenAIClient:
    """Stands in for the network boundary. Records the model it was asked for."""

    def __init__(self, answer: str | None):
        self._answer = answer
        self.seen_model: str | None = None
        self.chat = self

    @property
    def completions(self):
        return self

    async def create(self, *, model, messages, **kw):
        self.seen_model = model
        self.kwargs = kw

        class _M:
            content = structured(self._answer)

        class _C:
            message = _M()

        class _R:
            choices = [_C()]

        return _R()


@pytest.mark.asyncio
async def test_judge_yes_no_reads_a_yes_from_an_openai_shaped_judge(monkeypatch):
    """Provider dispatch, not any particular role: the judge is declared here so
    the test survives whichever roles `config/models.yaml` happens to hold."""
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="declared-by-this-test", provider="openai"),
    )
    client = _FakeOpenAIClient("yes")
    got = await judges_mod.judge_yes_no(
        "any-role", "does it name a person?", "Karpathy said X", client=client
    )
    assert got is True
    assert client.seen_model == "declared-by-this-test"


class _FakeAnthropicClient:
    """Anthropic's message shape differs from OpenAI's — this pins the dispatch."""

    def __init__(self, answer: str | None):
        self._answer = answer
        self.seen_model: str | None = None
        self.messages = self

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.seen_model = model

        class _Block:
            text = structured(self._answer)

        class _R:
            content = [_Block()]

        return _R()


@pytest.mark.asyncio
async def test_merge_gate_judge_dispatches_to_anthropic(monkeypatch):
    """The gates declare an Anthropic judge — a different family from the
    gpt-5.6-luna subject, so it is not grading its own output."""
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    from eval._shared.judges import judge_yes_no

    client = _FakeAnthropicClient("no")
    got = await judge_yes_no("merge_gates", "q?", "some reply", client=client)
    assert got is False
    assert client.seen_model == "claude-sonnet-5"


class _FakeThinkingAnthropicClient(_FakeAnthropicClient):
    """A reasoning judge emits a thinking block before its answer. Picking
    content[0] blindly raises AttributeError — observed live on claude-sonnet-5."""

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.seen_model = model

        class _Thinking:
            type = "thinking"
            signature = "abc"

        class _Text:
            type = "text"
            text = structured(self._answer)

        class _R:
            content = [_Thinking(), _Text()]

        return _R()


@pytest.mark.asyncio
async def test_judge_reads_past_a_reasoning_block(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    from eval._shared.judges import judge_yes_no

    got = await judge_yes_no(
        "merge_gates", "q?", "reply", client=_FakeThinkingAnthropicClient("yes")
    )
    assert got is True


def test_guard_also_covers_the_sub_agent_model(monkeypatch):
    """ask_about_content — the answer_faithfulness subject — runs on
    sub_agent_primary, not primary. A judge equal to it is still self-judging."""
    import core.judges as judges

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(
        judges,
        "load_models",
        lambda: {
            "primary": {"model": "some-other-model"},
            "sub_agent_primary": {"model": "gpt-5.6-luna"},
            "judges": {"merge_gates": {"model": "gpt-5.6-luna", "provider": "openai"}},
        },
    )
    with pytest.raises(ValueError, match="grade its own"):
        resolve_judge("merge_gates")


def test_unknown_provider_is_rejected_not_assumed(monkeypatch):
    import core.judges as judges

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(
        judges,
        "load_models",
        lambda: {
            "primary": {"model": "x"},
            "judges": {"merge_gates": {"model": "y", "provider": "open_ai"}},
        },
    )
    with pytest.raises(ValueError, match="unknown provider"):
        resolve_judge("merge_gates")


@pytest.mark.asyncio
async def test_a_typesafe_judge_cannot_answer_a_yes_no_text_question(monkeypatch):
    """Jev returns probabilities, not text; routed through the yes/no path it
    would land on the OpenAI SDK by default dispatch."""
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="jev-1.14.0", provider="typesafe"),
    )
    with pytest.raises(ValueError, match="typesafe"):
        await judges_mod.judge_yes_no(
            "any-role", "q?", "reply", client=_FakeOpenAIClient("yes")
        )


class _FakeJevResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self) -> dict:
        return self._body


class _FakeJevClient:
    """Stands in for the TypeSafe HTTP boundary; records what was posted."""

    def __init__(self, status_code: int = 200, body: dict | None = None):
        self._response = _FakeJevResponse(status_code, body or {})
        self.posted: list[dict] = []

    async def aclose(self):
        pass

    async def post(self, url, *, json, headers, timeout):
        self.posted.append({"url": url, "json": json, "headers": headers})
        return self._response


@pytest.mark.asyncio
async def test_ask_jev_posts_one_request_and_returns_answers_by_id(monkeypatch):
    from eval._shared.judges import ask_jev

    monkeypatch.setenv("JEV_API_KEY", "test-key")
    answers = {"gap-named": {"type": "noul", "noul": 0.9}}
    client = _FakeJevClient(body={"model": "jev-1.14.0", "answers": answers})
    questions = {"gap-named": {"type": "noul", "instructions": "Does `reply` …?"}}

    got = await ask_jev(
        JudgeSpec(model="jev-1.14.0", provider="typesafe"),
        questions,
        {"reply": "text"},
        client=client,
    )

    assert got == answers
    (call,) = client.posted
    assert call["json"] == {
        "model": "jev-1.14.0",
        "state": {"reply": "text"},
        "questions": questions,
    }
    assert call["headers"]["Authorization"] == "Bearer test-key"


def _span_recorder(monkeypatch):
    """Route the eval tracer to memory and return the exporter."""
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exported))
    monkeypatch.setattr(
        otel_trace, "get_tracer", lambda *a, **k: provider.get_tracer(*a)
    )
    return exported


@pytest.mark.asyncio
async def test_a_jev_call_is_traced_with_what_it_was_sent_and_returned(monkeypatch):
    import json

    from eval._shared.judges import ask_jev

    exported = _span_recorder(monkeypatch)
    answers = {"gap-named": {"type": "noul", "noul": 0.9}}
    client = _FakeJevClient(body={"answers": answers})

    await ask_jev(
        JudgeSpec(model="jev-1.14.0", provider="typesafe"),
        {"gap-named": {"type": "noul", "instructions": "?"}},
        {"reply": "text"},
        client=client,
    )

    [span] = exported.get_finished_spans()
    assert span.name == "jev"
    sent = json.loads(span.attributes["langfuse.observation.input"])
    assert sent["state"] == {"reply": "text"}
    assert json.loads(span.attributes["langfuse.observation.output"]) == answers
    assert span.attributes["langfuse.observation.metadata.model"] == "jev-1.14.0"


@pytest.mark.asyncio
async def test_a_text_judge_call_is_traced_with_its_prompt_and_answer(monkeypatch):
    from eval._shared import judges as judges_mod

    exported = _span_recorder(monkeypatch)
    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="judge-under-test", provider="openai"),
    )

    await judges_mod.judge_yes_no(
        "any-role",
        "Did it name the gap?",
        "It names the gap.",
        client=_FakeOpenAIClient("yes"),
    )

    [span] = exported.get_finished_spans()
    assert span.name == "judge"
    assert "Did it name the gap?" in span.attributes["langfuse.observation.input"]
    assert json.loads(span.attributes["langfuse.observation.output"])["answer"] == "yes"
    assert span.attributes["langfuse.observation.metadata.model"] == "judge-under-test"


@pytest.mark.asyncio
async def test_a_jev_http_error_is_no_answer(monkeypatch):
    from eval._shared.judges import JudgeDidNotAnswer, ask_jev

    client = _FakeJevClient(status_code=422, body={"detail": "bad questions"})
    with pytest.raises(JudgeDidNotAnswer, match="422"):
        await ask_jev(
            JudgeSpec(model="jev-1.14.0", provider="typesafe"),
            {"q": {"type": "noul", "instructions": "?"}},
            {"reply": "text"},
            client=client,
        )


@pytest.mark.asyncio
async def test_a_jev_timeout_is_no_answer():
    import httpx

    from eval._shared.judges import JudgeDidNotAnswer, ask_jev

    class _TimingOut:
        async def post(self, *args, **kwargs):
            raise httpx.ReadTimeout("slow")

    with pytest.raises(JudgeDidNotAnswer, match="ReadTimeout"):
        await ask_jev(
            JudgeSpec(model="jev-1.14.0", provider="typesafe"),
            {"q": {}},
            {"reply": "text"},
            client=_TimingOut(),
        )


@pytest.mark.asyncio
async def test_a_question_jev_did_not_answer_is_no_answer(monkeypatch):
    """Every asked id must come back; a partial answer set is not read as
    the questions it happened to cover."""
    from eval._shared.judges import JudgeDidNotAnswer, ask_jev

    client = _FakeJevClient(
        body={"answers": {"gap-named": {"type": "noul", "noul": 0.9}}}
    )
    with pytest.raises(JudgeDidNotAnswer, match="next-step"):
        await ask_jev(
            JudgeSpec(model="jev-1.14.0", provider="typesafe"),
            {"gap-named": {}, "next-step": {}},
            {"reply": "text"},
            client=client,
        )


def test_a_cascade_whose_first_judge_has_no_thresholds_refuses_to_run(monkeypatch):
    """Without thresholds nothing says when Jev's answer stands; asking for a
    cascade then is an error, not a run judged by the last judge alone."""
    from eval._shared import judges as judges_mod

    jev = {k: v for k, v in _JEV.items() if k != "thresholds"}
    _listed(monkeypatch, [jev, _CLAUDE], mode="cascade")

    with pytest.raises(ValueError, match="thresholds"):
        judges_mod.resolve_cascade("merge_gates")


def test_malformed_declaration_names_the_role(monkeypatch):
    import core.judges as judges

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(
        judges,
        "load_models",
        lambda: {"primary": {"model": "x"}, "judges": {"merge_gates": {"model": "y"}}},
    )
    with pytest.raises(ValueError, match="merge_gates"):
        resolve_judge("merge_gates")


class _FakePreambleAnthropicClient(_FakeAnthropicClient):
    """Some judges emit a preamble text block before the verdict block."""

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.seen_model = model

        class _Pre:
            type = "text"
            # Contains the opposite verdict word — a substring test reads this
            # as the answer and inverts the judgement.
            text = "The question is whether the answer is yes."

        class _Ans:
            type = "text"
            text = structured(self._answer)

        class _R:
            content = [_Pre(), _Ans()]

        return _R()


@pytest.mark.asyncio
async def test_verdict_comes_from_the_last_answer_token_not_a_preamble(monkeypatch):
    """A preamble mentioning either word must not decide the verdict."""
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    from eval._shared.judges import judge_yes_no

    got = await judge_yes_no(
        "merge_gates", "q?", "reply", client=_FakePreambleAnthropicClient("no")
    )
    assert got is False


class _FakeTruncatedAnthropicClient(_FakeAnthropicClient):
    """The whole token budget goes on the thinking block, so the reply carries
    no text block at all — measured on claude-sonnet-5, 2026-09-13."""

    async def create(self, *, model, max_tokens, system, messages, **_):
        self.seen_model = model

        class _Thinking:
            type = "thinking"
            signature = "abc"

        class _R:
            content = [_Thinking()]
            stop_reason = "max_tokens"

        return _R()


@pytest.mark.asyncio
async def test_a_judge_that_never_answered_raises_rather_than_voting_no(monkeypatch):
    """No text block is no verdict."""
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    from eval._shared.judges import JudgeDidNotAnswer, judge_yes_no

    with pytest.raises(JudgeDidNotAnswer, match="max_tokens"):
        await judge_yes_no(
            "merge_gates", "q?", "reply", client=_FakeTruncatedAnthropicClient("")
        )


@pytest.mark.asyncio
async def test_an_openai_judge_that_returned_no_content_raises(monkeypatch):
    """`content: None` lands on the same silent False the Anthropic path did —
    reachable via a content filter, a server-side length cap, or a reasoning
    model that returned only reasoning."""
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="declared-by-this-test", provider="openai"),
    )
    with pytest.raises(judges_mod.JudgeDidNotAnswer, match="finish_reason"):
        await judges_mod.judge_yes_no(
            "any-role", "q?", "reply", client=_FakeOpenAIClient(None)
        )


def test_pass_probability_of_a_noul_expecting_no_is_one_minus_p_yes():
    """A rubric expecting "no" passes when the judge says no, so a P(yes) of
    0.2 is a 0.8 chance the check passed."""
    from eval._shared.judges import pass_probability

    answer = {"type": "noul", "noul": 0.2}
    assert pass_probability(answer, expected="no") == pytest.approx(0.8)


def test_pass_probability_of_a_choice_sums_the_passing_options():
    """Two passing options at .30 each beat one failing option at .40: the
    verdict is the pass event, not the top option."""
    from eval._shared.judges import pass_probability

    answer = {
        "type": "choice",
        "choice": "credited-to-source",
        "probabilities": {
            "none": 0.30,
            "labelled-general": 0.30,
            "credited-to-source": 0.40,
        },
    }
    p = pass_probability(answer, pass_on=["none", "labelled-general"])
    assert p == pytest.approx(0.60)


def test_a_choice_whose_probabilities_do_not_sum_to_one_is_no_answer():
    """A malformed map read as a pass probability would be a verdict nobody
    gave; it raises, so the cascade falls back instead of scoring it."""
    from eval._shared.judges import JudgeDidNotAnswer, pass_probability

    answer = {"type": "choice", "probabilities": {"none": 0.5, "other": 0.2}}
    with pytest.raises(JudgeDidNotAnswer, match="sum"):
        pass_probability(answer, pass_on=["none"])


def test_a_passing_option_missing_from_the_answer_is_no_answer():
    from eval._shared.judges import JudgeDidNotAnswer, pass_probability

    answer = {"type": "choice", "probabilities": {"none": 1.0}}
    with pytest.raises(JudgeDidNotAnswer, match="labelled-general"):
        pass_probability(answer, pass_on=["none", "labelled-general"])


@pytest.mark.parametrize(
    ("p_pass", "verdict"),
    [(0.7, True), (0.95, True), (0.3, False), (0.05, False), (0.5, None)],
)
def test_band_settles_confident_answers_and_leaves_the_rest_undecided(p_pass, verdict):
    """At or past a cut the first judge's answer stands; strictly inside the
    band it decides nothing, and the cascade asks the fallback judge."""
    from eval._shared.judges import band_verdict

    assert band_verdict(p_pass, band=(0.3, 0.7)) is verdict


# Characterization: today's answer handling, wrong as it is (issue #642). Pinned
# so the judge refactor cannot change it silently; each fix flips its test.


@pytest.mark.asyncio
async def test_a_non_answer_is_no_answer_not_a_no(monkeypatch):
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="declared-by-this-test", provider="openai"),
    )
    with pytest.raises(judges_mod.JudgeDidNotAnswer):
        await judges_mod.judge_yes_no(
            "any-role", "q?", "reply", client=_FakeOpenAIClient("I cannot judge this")
        )


def test_currently_a_malformed_jev_answer_escapes_as_key_error():
    from eval._shared.judges import pass_probability

    with pytest.raises(KeyError):
        pass_probability({"type": "noul"}, expected="yes")


def test_currently_an_out_of_range_probability_is_used_as_is():
    from eval._shared.judges import pass_probability

    assert pass_probability({"type": "noul", "noul": 1.4}, expected="yes") == 1.4


def _listed(monkeypatch, judges_list, mode="single"):
    """models.yaml with `merge_gates` declared as an ordered list of judges."""
    import core.judges as judges

    from eval._shared import judges as judges_mod

    models = {
        "primary": {"model": "subject-model"},
        "judges": {"merge_gates": {"mode": mode, "judges": judges_list}},
    }
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.delenv("EVAL_JUDGE_MODE", raising=False)
    monkeypatch.setattr(judges, "load_models", lambda: models)
    monkeypatch.setattr(judges_mod, "load_models", lambda: models)


_JEV = {
    "model": "jev-1.14.0",
    "provider": "typesafe",
    "thresholds": {"pass": 0.7, "fail": 0.3},
}
_CLAUDE = {"model": "claude-sonnet-5", "provider": "anthropic"}


def test_the_last_judge_in_the_list_is_the_role_judge(monkeypatch):
    _listed(monkeypatch, [_JEV, _CLAUDE])

    spec = resolve_judge("merge_gates")

    assert (spec.model, spec.provider) == ("claude-sonnet-5", "anthropic")


def test_the_first_judge_in_the_list_answers_first(monkeypatch):
    _listed(monkeypatch, [_JEV, _CLAUDE], mode="cascade")

    spec = resolve_judge("merge_gates.first")

    assert (spec.model, spec.provider) == ("jev-1.14.0", "typesafe")


def test_a_cascade_reads_the_first_judges_thresholds_as_fail_and_pass(monkeypatch):
    from eval._shared import judges as judges_mod

    _listed(monkeypatch, [_JEV, _CLAUDE], mode="cascade")

    cascade = judges_mod.resolve_cascade("merge_gates")

    assert (cascade.mode, cascade.band) == ("cascade", (0.3, 0.7))


@pytest.mark.parametrize(
    "last",
    [
        {"model": "jev-1.14.0", "provider": "typesafe"},
        {**_CLAUDE, "thresholds": {"pass": 0.7, "fail": 0.3}},
    ],
    ids=["typesafe", "with thresholds"],
)
def test_the_last_judge_must_answer_every_question_itself(monkeypatch, last):
    """The last judge answers whatever is left, in text; a judge that hands
    questions on has nothing after it to hand them to."""
    _listed(monkeypatch, [_JEV, last])

    with pytest.raises(ValueError, match="last judge"):
        resolve_judge("merge_gates")


@pytest.mark.parametrize(
    "thresholds",
    [None, {"pass": 0.3, "fail": 0.7}, {"pass": 1.2, "fail": 0.3}, {"pass": 0.7}],
    ids=["missing", "fail above pass", "out of range", "fail missing"],
)
@pytest.mark.parametrize("role", ["merge_gates", "merge_gates.first"])
def test_a_judge_before_the_last_needs_a_fail_below_its_pass(
    monkeypatch, thresholds, role
):
    """A judge that hands questions on decides only outside its thresholds;
    without a sound pair it either decides nothing or decides everything."""
    jev = {k: v for k, v in _JEV.items() if k != "thresholds"}
    if thresholds is not None:
        jev["thresholds"] = thresholds
    _listed(monkeypatch, [jev, _CLAUDE])

    with pytest.raises(ValueError, match="thresholds"):
        resolve_judge(role)


def test_no_judge_in_the_list_may_be_a_subject_model(monkeypatch):
    """Resolving the last judge still refuses a list whose first judge is the
    model being graded."""
    _listed(monkeypatch, [{**_JEV, "model": "subject-model"}, _CLAUDE])

    with pytest.raises(ValueError, match="grade its own"):
        resolve_judge("merge_gates")


def test_the_judge_model_override_replaces_only_the_last_judge(monkeypatch):
    _listed(monkeypatch, [_JEV, _CLAUDE], mode="cascade")
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "claude-opus-5-5")

    assert resolve_judge("merge_gates").model == "claude-opus-5-5"
    assert resolve_judge("merge_gates.first").model == "jev-1.14.0"


def test_a_mode_other_than_single_or_cascade_is_refused(monkeypatch):
    """A misspelled mode would otherwise run as single without saying so."""
    from eval._shared import judges as judges_mod

    _listed(monkeypatch, [_JEV, _CLAUDE], mode="cascde")

    with pytest.raises(ValueError, match="single.*cascade"):
        judges_mod.resolve_cascade("merge_gates")


def test_a_cascade_of_more_than_two_judges_is_refused(monkeypatch):
    """The chain builds one judge ahead of the last; a middle judge would be
    skipped without a word."""
    from eval._shared import judges as judges_mod

    _listed(monkeypatch, [_JEV, {**_JEV, "model": "jev-2"}, _CLAUDE], mode="cascade")

    with pytest.raises(ValueError, match="two judges"):
        judges_mod.resolve_cascade("merge_gates")


class _StructuredAnthropic:
    """Records the request and answers with the JSON a structured-output call
    returns, after a thinking block."""

    def __init__(self, payload: str):
        self._payload = payload
        self.kwargs: dict = {}
        self.messages = self

    async def create(self, **kwargs):
        self.kwargs = kwargs

        class _Thinking:
            type = "thinking"

        class _Text:
            type = "text"
            text = self._payload

        class _R:
            content = [_Thinking(), _Text()]
            stop_reason = "end_turn"

        return _R()


@pytest.mark.asyncio
async def test_the_text_judge_answers_through_a_schema_with_reasoning_first(
    monkeypatch,
):
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="claude-test", provider="anthropic"),
    )
    client = _StructuredAnthropic(
        '{"reasoning": "It names Karpathy.", "answer": "yes"}'
    )

    got = await judges_mod.judge_yes_no(
        "r", "names a person?", "Karpathy", client=client
    )

    assert got is True
    schema = client.kwargs["output_config"]["format"]["schema"]
    assert list(schema["properties"]) == ["reasoning", "answer"]
    assert schema == {
        "type": "object",
        "properties": {
            "reasoning": {"type": "string"},
            "answer": {"type": "string", "enum": ["yes", "no"]},
        },
        "required": ["reasoning", "answer"],
        "additionalProperties": False,
    }


@pytest.mark.asyncio
async def test_an_openai_judge_is_asked_for_the_strict_schema(monkeypatch):
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="gpt-test", provider="openai"),
    )
    client = _FakeOpenAIClient("yes")

    await judges_mod.judge_yes_no("r", "q?", "reply", client=client)

    fmt = client.kwargs["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"] == judges_mod._answer_schema(("yes", "no"))


@pytest.mark.asyncio
async def test_a_choice_judge_is_offered_exactly_the_option_keys(monkeypatch):
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="claude-test", provider="anthropic"),
    )
    client = _StructuredAnthropic('{"reasoning": "r", "answer": "cites"}')

    got = await judges_mod.judge_choice(
        "r", "q?", {"cites": "names it", "silent": "does not"}, "reply", client=client
    )

    assert got == "cites"
    schema = client.kwargs["output_config"]["format"]["schema"]
    assert schema["properties"]["answer"]["enum"] == ["cites", "silent"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        "yes",
        '{"reasoning": "unsure", "answer": "maybe"}',
        '{"reasoning": "x"}',
        '{"answer": "yes"}',
        '{"reasoning": null, "answer": "yes"}',
        '{"reasoning": "x", "answer": "yes", "extra": 1}',
    ],
    ids=[
        "plain text",
        "answer outside the enum",
        "no answer field",
        "no reasoning field",
        "reasoning not a string",
        "a property outside the schema",
    ],
)
async def test_a_reply_that_is_not_a_structured_answer_is_no_answer(
    monkeypatch, payload
):
    """Only the full schema object is an answer; anything else is no answer, never a guessed verdict."""
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: JudgeSpec(model="claude-test", provider="anthropic"),
    )

    with pytest.raises(judges_mod.JudgeDidNotAnswer):
        await judges_mod.judge_yes_no(
            "r", "q?", "reply", client=_StructuredAnthropic(payload)
        )


@pytest.mark.asyncio
async def test_a_jev_client_the_call_opens_is_closed_after_it(monkeypatch):
    """A client the call creates is the call's to close; an injected one is not."""
    from eval._shared import judges as judges_mod

    class _Client:
        closed = False

        async def post(self, url, *, json, headers, timeout):
            class _Resp:
                status_code = 200

                def json(self):
                    return {"answers": {"q": {"type": "noul", "noul": 0.9}}}

            return _Resp()

        async def aclose(self):
            _Client.closed = True

    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Client())

    await judges_mod.ask_jev(
        JudgeSpec(model="jev-test", provider="typesafe"),
        {"q": {"type": "noul", "instructions": "?"}},
        {"reply": "r"},
    )

    assert _Client.closed
