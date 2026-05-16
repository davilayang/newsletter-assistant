from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _make_context() -> MagicMock:
    import asyncio

    async def _wait(tasks: list) -> None:
        for task in tasks:
            try:
                await asyncio.shield(task)
            except Exception:
                pass

    ctx = MagicMock()
    ctx.session = MagicMock()
    ctx.speech_handle = MagicMock()
    ctx.speech_handle.interrupted = False
    ctx.speech_handle.wait_if_not_interrupted = _wait
    return ctx


@pytest.mark.asyncio
async def test_fetch_user_content_emits_canonical_id() -> None:
    """fetch_user_content emits a content_id derived from the normalised URL
    (query/fragment stripped). Pins the existing canonical behaviour so the
    cycle-5 consistency refactor cannot regress it silently."""
    captured: dict[str, str] = {}

    async def _record_extract(content, content_id, caller, *, context=None):
        captured["content_id"] = content_id
        return f"[content_id: {content_id}]\n\nbody"

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=None),
        patch("agent.tools.content.store.get_content_by_url", return_value=None),
        patch("agent.tools.content.fetch_and_cache", return_value="body"),
        patch("agent.tools.content.extract_content", side_effect=_record_extract),
    ):
        from agent.tools.content import fetch_user_content

        await fetch_user_content._func(
            _make_context(),
            url="https://example.com/post?utm_source=x#frag",
        )

    assert captured["content_id"] == "web::https://example.com/post"


@pytest.mark.asyncio
async def test_fetch_user_content_cache_hit_touches_cached_row() -> None:
    cached = MagicMock()
    cached.content_id = "medium::https://example.com/article"
    cached.content_md = "cached content"

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=None),
        patch("agent.tools.content.store.get_content_by_url", return_value=cached),
        patch("agent.tools.content.store.touch_content") as mock_touch,
        patch(
            "agent.tools.content.extract_content",
            new_callable=AsyncMock,
            return_value="extracted",
        ),
        patch("agent.tools.content.fetch_and_cache") as mock_fetch,
    ):
        from agent.tools.content import fetch_user_content

        result = await fetch_user_content._func(
            _make_context(),
            url="https://example.com/article",
        )

    assert result == "extracted"
    mock_touch.assert_called_once_with(cached.content_id)
    mock_fetch.assert_not_called()


@pytest.mark.asyncio
async def test_ask_about_content_touches_cached_row() -> None:
    cached = MagicMock()
    cached.content_id = "medium::https://example.com/article"
    cached.content_md = "full content"

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=cached),
        patch("agent.tools.content.store.touch_content") as mock_touch,
        patch(
            "agent.tools.content.sub_agent_call",
            new_callable=AsyncMock,
            return_value=MagicMock(text="answer"),
        ),
    ):
        from agent.tools.content import ask_about_content

        result = await ask_about_content._func(
            _make_context(),
            content_id=cached.content_id,
            question="What does it say?",
        )

    assert result == "answer"
    mock_touch.assert_called_once_with(cached.content_id)
