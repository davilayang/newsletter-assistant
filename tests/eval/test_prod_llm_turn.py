# tests/eval/test_prod_llm_turn.py
# Driving a probe turn through the production LLM object.
#
# The harness used to call the OpenAI SDK directly and assemble its own
# request. That is why two crash-on-every-session bugs shipped invisibly: a
# websocket transport that failed every call, and a wrong kwarg name
# (`max_completion_tokens` vs `max_output_tokens`) that killed the job process.
# Neither could be seen by a suite that never instantiates the plugin.
#
# `run_turn` streams through whatever LLM the production factory built, so the
# API surface, transport and kwargs are production's, not the harness's.

from types import SimpleNamespace

import pytest

from eval._shared.prod_llm import run_turn
from livekit.agents.llm import ChatChunk, ChoiceDelta, FunctionToolCall


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __aiter__(self):
        async def gen():
            for c in self._chunks:
                yield c

        return gen()

    async def aclose(self):
        self.closed = True


class _FakeLLM:
    """Stands in for a livekit `LLM`; records what it was handed."""

    def __init__(self, chunks):
        self._chunks = chunks
        self.chat_ctx = None
        self.tools = None

    def chat(self, *, chat_ctx, tools, **kw):
        self.chat_ctx = chat_ctx
        self.tools = tools
        return _FakeStream(self._chunks)


def _text_chunk(text):
    return ChatChunk(id="x", delta=ChoiceDelta(role="assistant", content=text))


def _tool_chunk(name, args, call_id="c0"):
    return ChatChunk(
        id="x",
        delta=ChoiceDelta(
            role="assistant",
            tool_calls=[FunctionToolCall(name=name, arguments=args, call_id=call_id)],
        ),
    )


MESSAGES = [
    {"role": "system", "content": "S"},
    {"role": "user", "content": "read medium"},
]


@pytest.mark.asyncio
async def test_collects_streamed_text():
    llm = _FakeLLM([_text_chunk("Here's "), _text_chunk("the digest.")])
    result = await run_turn(MESSAGES, tools=[], llm=llm)
    assert result.text == "Here's the digest."


@pytest.mark.asyncio
async def test_collects_tool_calls_with_arguments():
    llm = _FakeLLM([_tool_chunk("fetch_subscription", '{"source": "medium"}')])
    result = await run_turn(MESSAGES, tools=[], llm=llm)
    assert [(t.name, t.arguments) for t in result.tool_calls] == [
        ("fetch_subscription", '{"source": "medium"}')
    ]


@pytest.mark.asyncio
async def test_text_is_none_when_the_turn_was_only_a_tool_call():
    """Probes distinguish 'said nothing, called a tool' from 'answered'."""
    llm = _FakeLLM([_tool_chunk("recall", "{}")])
    result = await run_turn(MESSAGES, tools=[], llm=llm)
    assert result.text is None


@pytest.mark.asyncio
async def test_hands_the_llm_a_production_shaped_context():
    """The context passed to the LLM must render as production's items —
    system prompt as an input item, not stripped into `instructions`."""
    llm = _FakeLLM([_text_chunk("ok")])
    await run_turn(MESSAGES, tools=[], llm=llm)
    items, _ = llm.chat_ctx.to_provider_format(format="openai.responses")
    assert items[0] == {"role": "system", "content": "S"}


class TestLLMProviderRegistration:
    """eval must not import the agent package: `newsletter-agent` already
    depends on `newsletter-eval`, so an eval -> agent edge is a dependency
    cycle. The test layer (which may import both) registers a provider
    instead."""

    def test_unregistered_provider_raises_a_pointed_error(self, monkeypatch):
        import eval._shared.prod_llm as mod

        monkeypatch.setattr(mod, "_llm_provider", None)
        with pytest.raises(RuntimeError, match="register_llm_provider"):
            mod.build_llm("primary")

    def test_registered_provider_is_used(self, monkeypatch):
        import eval._shared.prod_llm as mod

        sentinel = object()
        monkeypatch.setattr(mod, "_llm_provider", None)
        mod.register_llm_provider(lambda key: sentinel)
        try:
            assert mod.build_llm("primary") is sentinel
        finally:
            mod.register_llm_provider(None)

    def test_eval_package_does_not_import_the_agent_package(self):
        """A grep-level guard: the import would work in the dev workspace and
        fail as a cycle when the packages are built."""
        import pathlib
        import re

        src = pathlib.Path("packages/eval/src")
        offenders = [
            f"{p}:{i}"
            for p in src.rglob("*.py")
            for i, line in enumerate(p.read_text().splitlines(), 1)
            if re.match(r"\s*(from agent[\. ]|import agent\b)", line)
        ]
        assert not offenders, f"eval imports the agent package: {offenders}"


@pytest.mark.asyncio
async def test_a_turn_with_neither_text_nor_a_tool_call_raises():
    """A stream that yields nothing is a lost reply, not a silent agent.

    Every ban-list assertion downstream is *satisfied* by "", so a dropped reply
    would pass a probe asserting only what must not be said.
    """
    llm = _FakeLLM([])
    with pytest.raises(RuntimeError, match="no text and no tool call"):
        await run_turn([{"role": "user", "content": "hi"}], tools=[], llm=llm)


class _StoredResponses:
    """Stands in for `AsyncOpenAI().responses`: returns one stored response."""

    def __init__(self, summaries, reasoning_tokens):
        self.retrieved: list[str] = []
        self._response = SimpleNamespace(
            output=[
                SimpleNamespace(
                    type="reasoning",
                    summary=[SimpleNamespace(text=t) for t in summaries],
                ),
            ],
            usage=SimpleNamespace(
                output_tokens_details=SimpleNamespace(reasoning_tokens=reasoning_tokens)
            ),
        )

    async def retrieve(self, response_id):
        self.retrieved.append(response_id)
        return self._response


@pytest.mark.asyncio
async def test_prints_the_reasoning_of_the_stored_response(capsys):
    """A red probe's report carries why the model chose what it did."""
    llm = _FakeLLM(
        [ChatChunk(id="resp_1", delta=ChoiceDelta(role="assistant", content="Ok"))]
    )
    llm._client = SimpleNamespace(
        responses=_StoredResponses(["Note or brief?", "Ask."], 412)
    )
    await run_turn(MESSAGES, tools=[], llm=llm)
    assert llm._client.responses.retrieved == ["resp_1"]
    assert "reasoning (412 tokens): Note or brief? Ask." in capsys.readouterr().out


@pytest.mark.asyncio
async def test_a_failed_reasoning_lookup_does_not_fail_the_turn(capsys):
    """The reasoning line is diagnostic; losing it must not turn a probe red."""

    async def unreachable(response_id):
        raise TimeoutError

    llm = _FakeLLM(
        [ChatChunk(id="resp_1", delta=ChoiceDelta(role="assistant", content="Ok"))]
    )
    llm._client = SimpleNamespace(responses=SimpleNamespace(retrieve=unreachable))
    result = await run_turn(MESSAGES, tools=[], llm=llm)
    assert result.text == "Ok"
    assert "reasoning unavailable: TimeoutError" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_records_the_reasoning_as_a_span_for_langfuse(monkeypatch):
    """One span per turn, so a multi-turn `run_effects` case keeps each turn's."""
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
    llm = _FakeLLM(
        [ChatChunk(id="resp_1", delta=ChoiceDelta(role="assistant", content="Ok"))]
    )
    llm._client = SimpleNamespace(responses=_StoredResponses(["Note or brief?"], 412))
    await run_turn(MESSAGES, tools=[], llm=llm)
    [span] = exported.get_finished_spans()
    assert span.name == "reasoning"
    assert span.attributes["langfuse.observation.output"] == "Note or brief?"
    assert span.attributes["langfuse.observation.metadata.reasoning_tokens"] == 412


@pytest.mark.asyncio
async def test_total_ms_excludes_the_reasoning_lookup():
    """`run_effects` persists total_ms as the turn's duration; the lookup is
    eval-only overhead production never spends."""
    import asyncio

    stored = _StoredResponses(["x"], 1)
    slow_retrieve = stored.retrieve

    async def retrieve(response_id):
        await asyncio.sleep(0.3)
        return await slow_retrieve(response_id)

    llm = _FakeLLM(
        [ChatChunk(id="resp_1", delta=ChoiceDelta(role="assistant", content="Ok"))]
    )
    llm._client = SimpleNamespace(responses=SimpleNamespace(retrieve=retrieve))
    result = await run_turn(MESSAGES, tools=[], llm=llm)
    assert result.total_ms < 100


@pytest.mark.asyncio
async def test_a_stored_response_without_usage_does_not_fail_the_turn(capsys):
    """`Response.usage` is Optional in the SDK; an incomplete response has none."""
    stored = _StoredResponses(["Ask."], 0)
    stored._response.usage = None
    llm = _FakeLLM(
        [ChatChunk(id="resp_1", delta=ChoiceDelta(role="assistant", content="Ok"))]
    )
    llm._client = SimpleNamespace(responses=stored)
    result = await run_turn(MESSAGES, tools=[], llm=llm)
    assert result.text == "Ok"
    assert "reasoning (0 tokens): Ask." in capsys.readouterr().out
