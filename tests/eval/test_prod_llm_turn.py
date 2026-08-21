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

    `"".join([])` is indistinguishable from the model genuinely saying nothing,
    and downstream every ban-list assertion is *satisfied* by an empty string —
    so a dropped reply would pass a probe that asserts only what must not be
    said. Raising here keeps that from being scored at all.
    """
    llm = _FakeLLM([])
    with pytest.raises(RuntimeError, match="no text and no tool call"):
        await run_turn([{"role": "user", "content": "hi"}], tools=[], llm=llm)
