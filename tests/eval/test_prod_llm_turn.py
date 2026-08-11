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
