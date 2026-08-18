"""Judge registry — one declared judge per eval category, with an
independence guard so a judge can never be the model it is grading."""

import pytest

from eval._shared.judges import resolve_judge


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


def test_ab_tests_declares_two_families_so_a_verdict_can_be_cross_checked(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    assert resolve_judge("ab_tests.primary").provider == "openai"
    assert resolve_judge("ab_tests.secondary").provider == "anthropic"


class _FakeOpenAIClient:
    """Stands in for the network boundary. Records the model it was asked for."""

    def __init__(self, answer: str):
        self._answer = answer
        self.seen_model: str | None = None
        self.chat = self

    @property
    def completions(self):
        return self

    async def create(self, *, model, messages, **kw):
        self.seen_model = model

        class _M:
            content = self._answer

        class _C:
            message = _M()

        class _R:
            choices = [_C()]

        return _R()


@pytest.mark.asyncio
async def test_judge_yes_no_reads_a_yes_from_an_openai_shaped_judge(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    from eval._shared.judges import judge_yes_no

    client = _FakeOpenAIClient("yes")
    got = await judge_yes_no(
        "ab_tests.primary", "does it name a person?", "Karpathy said X", client=client
    )
    assert got is True
    assert client.seen_model == "gpt-4.1"


class _FakeAnthropicClient:
    """Anthropic's message shape differs from OpenAI's — this pins the dispatch."""

    def __init__(self, answer: str):
        self._answer = answer
        self.seen_model: str | None = None
        self.messages = self

    async def create(self, *, model, max_tokens, system, messages):
        self.seen_model = model

        class _Block:
            text = self._answer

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

    async def create(self, *, model, max_tokens, system, messages):
        self.seen_model = model

        class _Thinking:
            type = "thinking"
            signature = "abc"

        class _Text:
            type = "text"
            text = self._answer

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
