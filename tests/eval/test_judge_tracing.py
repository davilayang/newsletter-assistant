# tests/eval/test_judge_tracing.py
# What a merge-gate judge call leaves in Langfuse: each call a generation with
# its model and token usage (so Langfuse can price it), each question's result
# a verdict span that says who decided it and why the first judge did not, and
# never the API key.

import json

import pytest

from eval.merge_gates.turn_decisions.loader import Probe
from eval.merge_gates.turn_decisions.runner import _run_response_assertions

from ._judge_reply import structured


@pytest.fixture
def spans(monkeypatch):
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


class _Claude:
    def __init__(self, answer: str = "yes"):
        self.messages = self
        self._answer = answer

    async def create(self, *, model, max_tokens, system, messages, **_):
        answer = self._answer

        class _Text:
            type = "text"
            text = structured(answer)

        class _Usage:
            input_tokens = 120
            output_tokens = 1

        class _R:
            content = [_Text()]
            stop_reason = "end_turn"
            usage = _Usage()

        return _R()


class _Jev:
    def __init__(
        self, status: int = 200, answers: dict | None = None, error_text: str = ""
    ):
        self._status = status
        self._answers = answers or {}
        self._error_text = error_text or "unavailable"

    async def aclose(self):
        pass

    async def post(self, url, *, json, headers, timeout):
        status = self._status
        error_text = self._error_text
        body = {
            "answers": {
                q: self._answers[q] for q in json["questions"] if q in self._answers
            },
            "usage": {"input_tokens": 800, "output_tokens": 0},
        }

        class _Resp:
            status_code = status
            text = error_text if status != 200 else ""

            def json(self):
                return body

        return _Resp()


@pytest.fixture
def judges(monkeypatch):
    from eval._shared import judges as judges_mod

    specs = {
        "merge_gates": judges_mod.JudgeSpec(
            model="claude-sonnet-5", provider="anthropic"
        ),
        "merge_gates.first": judges_mod.JudgeSpec(
            model="jev-1.14.0", provider="typesafe"
        ),
    }
    monkeypatch.setattr(judges_mod, "resolve_judge", lambda role: specs[role])
    monkeypatch.setattr(
        judges_mod,
        "resolve_cascade",
        lambda role: judges_mod.Cascade(mode="cascade", band=(0.3, 0.7)),
    )

    class _Judges:
        claude = _Claude()
        jev = _Jev()

    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda *a, **kw: _Judges.claude)
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: _Judges.jev)
    return _Judges


def _probe(*questions: dict) -> Probe:
    return Probe.model_validate(
        {
            "name": "tracing_probe",
            "turns": [{"role": "user", "content": "how does BM25 work?"}],
            "response_llm_judge": list(questions),
        }
    )


def _named(exported, name: str) -> list:
    return [s for s in exported.get_finished_spans() if s.name == name]


@pytest.mark.asyncio
async def test_a_claude_judge_call_is_a_generation_with_model_and_usage(spans, judges):
    await _run_response_assertions(_probe({"question": "Does it name the gap?"}), "r")

    (call,) = _named(spans, "judge")
    assert call.attributes["langfuse.observation.type"] == "generation"
    assert call.attributes["langfuse.observation.model.name"] == "claude-sonnet-5"
    usage = json.loads(call.attributes["langfuse.observation.usage_details"])
    assert usage == {"input": 120, "output": 1}


@pytest.mark.asyncio
async def test_a_jev_call_is_a_generation_with_model_and_usage(spans, judges):
    judges.jev = _Jev(answers={"gap-named": {"type": "noul", "noul": 0.95}})

    await _run_response_assertions(
        _probe({"id": "gap-named", "jev": True, "question": "Does it name the gap?"}),
        "r",
    )

    (call,) = _named(spans, "jev")
    assert call.attributes["langfuse.observation.type"] == "generation"
    assert call.attributes["langfuse.observation.model.name"] == "jev-1.14.0"
    usage = json.loads(call.attributes["langfuse.observation.usage_details"])
    assert usage == {"input": 800, "output": 0}


@pytest.mark.asyncio
async def test_a_verdict_names_why_the_first_judge_did_not_decide(spans, judges):
    judges.jev = _Jev(status=503)

    await _run_response_assertions(
        _probe({"id": "gap-named", "jev": True, "question": "Does it name the gap?"}),
        "r",
    )

    (verdict,) = _named(spans, "verdict")
    assert verdict.attributes["langfuse.observation.metadata.decided_by"] == "claude"
    assert "503" in verdict.attributes["langfuse.observation.metadata.error"]


@pytest.mark.asyncio
async def test_no_span_carries_the_jev_api_key(spans, judges, monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "jev-secret-do-not-trace")
    judges.jev = _Jev(answers={"gap-named": {"type": "noul", "noul": 0.95}})

    await _run_response_assertions(
        _probe({"id": "gap-named", "jev": True, "question": "Does it name the gap?"}),
        "r",
    )

    _assert_no_secret(spans, "jev-secret-do-not-trace")


@pytest.mark.asyncio
async def test_no_span_carries_a_key_the_provider_echoed_in_an_error(
    spans, judges, monkeypatch
):
    """An error body can repeat the request's credential; the error text a span
    keeps must have it removed."""
    monkeypatch.setenv("JEV_API_KEY", "jev-secret-do-not-trace")
    judges.jev = _Jev(
        status=401, error_text="invalid token: Bearer jev-secret-do-not-trace"
    )

    await _run_response_assertions(
        _probe({"id": "gap-named", "jev": True, "question": "Does it name the gap?"}),
        "r",
    )

    _assert_no_secret(spans, "jev-secret-do-not-trace")


async def test_no_span_carries_part_of_a_key_cut_by_the_error_length_limit(
    spans, judges, monkeypatch
):
    """The error body is shortened before it is stored; a key straddling the cut
    must not survive as a prefix."""
    monkeypatch.setenv("JEV_API_KEY", "jev-secret-do-not-trace")
    judges.jev = _Jev(
        status=401, error_text="x" * 285 + "Bearer jev-secret-do-not-trace"
    )

    await _run_response_assertions(
        _probe({"id": "gap-named", "jev": True, "question": "Does it name the gap?"}),
        "r",
    )

    _assert_no_secret(spans, "jev-secr")


def _assert_no_secret(spans, secret: str) -> None:
    """Attributes, events and the status description: every place a span keeps
    text an exporter sends on."""
    for span in spans.get_finished_spans():
        for value in span.attributes.values():
            assert secret not in str(value)
        for event in span.events:
            assert secret not in str(event.attributes)
        assert secret not in (span.status.description or "")


@pytest.mark.asyncio
async def test_no_span_carries_a_key_carried_by_a_transport_error(
    spans, judges, monkeypatch
):
    """A transport error's message can embed the request, header included."""
    import httpx

    monkeypatch.setenv("JEV_API_KEY", "jev-secret-do-not-trace")

    class _Leaky:
        async def aclose(self):
            pass

        async def post(self, *a, **kw):
            raise httpx.ConnectError(
                "connect failed for Authorization: Bearer jev-secret-do-not-trace"
            )

    judges.jev = _Leaky()

    await _run_response_assertions(
        _probe({"id": "gap-named", "jev": True, "question": "Does it name the gap?"}),
        "r",
    )

    _assert_no_secret(spans, "jev-secret-do-not-trace")


@pytest.mark.asyncio
async def test_a_question_no_judge_answered_still_leaves_a_verdict(spans, judges):
    """The probe ends as no answer, and the trace says which judges failed."""
    from eval._shared.judges import JudgeDidNotAnswer

    judges.jev = _Jev(status=503)
    judges.claude = _Claude(answer="")

    with pytest.raises(JudgeDidNotAnswer):
        await _run_response_assertions(
            _probe(
                {"id": "gap-named", "jev": True, "question": "Does it name the gap?"}
            ),
            "r",
        )

    (verdict,) = _named(spans, "verdict")
    assert verdict.attributes["langfuse.observation.output"] == "undecided"
    assert "503" in verdict.attributes["langfuse.observation.metadata.error"]


@pytest.mark.asyncio
async def test_an_openai_judge_call_is_a_generation_with_model_and_usage(
    spans, monkeypatch
):
    """The other text-judge provider reports usage under different names."""
    from eval._shared import judges as judges_mod

    monkeypatch.setattr(
        judges_mod,
        "resolve_judge",
        lambda role: judges_mod.JudgeSpec(model="gpt-judge-test", provider="openai"),
    )

    class _Usage:
        prompt_tokens = 90
        completion_tokens = 2

    class _Choice:
        finish_reason = "stop"

        class message:
            content = structured("yes")

    class _Resp:
        choices = [_Choice()]
        usage = _Usage()

    class _Completions:
        async def create(self, **kw):
            return _Resp()

    class _Client:
        class chat:
            completions = _Completions()

    await judges_mod.judge_yes_no("merge_gates", "q?", "r", client=_Client())

    (call,) = _named(spans, "judge")
    assert call.attributes["langfuse.observation.type"] == "generation"
    assert call.attributes["langfuse.observation.model.name"] == "gpt-judge-test"
    usage = json.loads(call.attributes["langfuse.observation.usage_details"])
    assert usage == {"input": 90, "output": 2}


class _StructuredClaude:
    def __init__(self, payload: str):
        self.messages = self
        self._payload = payload

    async def create(self, **kwargs):
        payload = self._payload

        class _Text:
            type = "text"
            text = payload

        class _Usage:
            input_tokens = 120
            output_tokens = 30

        class _R:
            content = [_Text()]
            stop_reason = "end_turn"
            usage = _Usage()

        return _R()


@pytest.mark.asyncio
async def test_a_text_judges_reasoning_is_kept_on_its_verdict(spans, judges):
    """Each answer is recoverable later: the verdict span keeps the judge's
    reasoning beside its answer."""
    judges.claude = _StructuredClaude(
        '{"reasoning": "The reply says the source does not explain BM25.", '
        '"answer": "yes"}'
    )

    await _run_response_assertions(
        _probe({"question": "Does it name the gap?", "expected": "yes"}), "r"
    )

    (verdict,) = _named(spans, "verdict")
    meta = "langfuse.observation.metadata."
    assert verdict.attributes[meta + "raw"] == '"yes"'
    assert verdict.attributes[meta + "reasoning"] == (
        "The reply says the source does not explain BM25."
    )
