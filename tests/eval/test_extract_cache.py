"""Phase 1 — prompt_cache_key wiring on extract() + judge calls."""

from types import SimpleNamespace

import pytest

from eval.benchmark.extraction.extract import extract


class _FakeCompletions:
    def __init__(self, captured: dict[str, object]) -> None:
        self._captured = captured

    async def create(self, **kwargs: object) -> object:
        self._captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            usage=SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=10,
                prompt_tokens_details=SimpleNamespace(cached_tokens=37),
            ),
        )


class _FakeChat:
    def __init__(self, captured: dict[str, object]) -> None:
        self.completions = _FakeCompletions(captured)


class _FakeClient:
    def __init__(self) -> None:
        self.captured: dict[str, object] = {}
        self.chat = _FakeChat(self.captured)


@pytest.mark.asyncio
async def test_extract_passes_prompt_cache_key() -> None:
    client = _FakeClient()
    await extract(
        client,  # type: ignore[arg-type]
        content="x",
        content_type="article",
        prompt="p",
        prompt_label="vA",
        content_id="cid-1",
    )
    extra_body = client.captured.get("extra_body")
    assert isinstance(extra_body, dict)
    assert extra_body["prompt_cache_key"] == "bench::extract::cid-1::vA"


@pytest.mark.asyncio
async def test_extract_captures_cached_tokens_from_usage() -> None:
    client = _FakeClient()
    result = await extract(
        client,  # type: ignore[arg-type]
        content="x",
        content_type="article",
        prompt="p",
        prompt_label="vA",
        content_id="cid-1",
    )
    assert result.cached_tokens == 37


@pytest.mark.asyncio
async def test_extract_defaults_cached_tokens_when_details_missing() -> None:
    captured: dict[str, object] = {}

    class _NoDetailsCompletions:
        async def create(self, **kwargs: object) -> object:
            captured.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=1),
            )

    class _NoDetailsClient:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=_NoDetailsCompletions())

    result = await extract(
        _NoDetailsClient(),  # type: ignore[arg-type]
        content="x",
        content_type="article",
        prompt="p",
        prompt_label="vA",
        content_id="cid-1",
    )
    assert result.cached_tokens == 0


# ---------- Cycle 1.3 — OpenAI judge cache key + content_id thread ----------


@pytest.mark.asyncio
async def test_openai_judge_passes_cache_key_and_captures_cached_tokens() -> None:
    from eval.benchmark.extraction.judges.openai_judge import JUDGE_ID, judge_pairwise

    captured: dict[str, object] = {}

    class _JudgeCompletions:
        async def create(self, **kwargs: object) -> object:
            captured.update(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"winner": "X", "confidence": "high"}'
                        )
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=500,
                    completion_tokens=20,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=400),
                ),
            )

    class _JudgeClient:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=_JudgeCompletions())

    verdict = await judge_pairwise(
        _JudgeClient(),  # type: ignore[arg-type]
        source="src",
        x="x",
        y="y",
        system_prompt="sys",
        content_id="cid-99",
    )
    extra_body = captured.get("extra_body")
    assert isinstance(extra_body, dict)
    assert extra_body["prompt_cache_key"] == f"bench::judge::{JUDGE_ID}::cid-99"
    assert verdict.cached_tokens == 400


# ---------- Cycle 1.4 — Anthropic judge cache_control on source block ----------


@pytest.mark.asyncio
async def test_anthropic_judge_marks_source_for_caching_and_captures_cached_tokens() -> None:
    from eval.benchmark.extraction.judges.anthropic_judge import judge_pairwise

    captured: dict[str, object] = {}

    class _Messages:
        async def create(self, **kwargs: object) -> object:
            captured.update(kwargs)
            return SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="text", text='{"winner": "Y", "confidence": "medium"}'
                    )
                ],
                usage=SimpleNamespace(
                    cache_read_input_tokens=123,
                    cache_creation_input_tokens=0,
                ),
            )

    class _AnthroClient:
        def __init__(self) -> None:
            self.messages = _Messages()

    verdict = await judge_pairwise(
        _AnthroClient(),  # type: ignore[arg-type]
        source="SRC TEXT",
        x="x-ext",
        y="y-ext",
        system_prompt="sys",
        content_id="cid-42",
    )
    msgs = captured.get("messages")
    assert isinstance(msgs, list) and len(msgs) == 1
    blocks = msgs[0]["content"]
    assert isinstance(blocks, list)
    # First block must carry the source AND cache_control: ephemeral.
    assert blocks[0].get("cache_control") == {"type": "ephemeral"}
    assert "SRC TEXT" in blocks[0]["text"]
    # Subsequent blocks (the per-pair X/Y) must NOT be cache-marked.
    assert all("cache_control" not in b for b in blocks[1:])
    assert verdict.cached_tokens == 123
