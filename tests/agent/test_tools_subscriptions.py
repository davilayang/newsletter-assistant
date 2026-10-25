from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent.subscriptions._identity import make_subscription_content_id


def _make_context() -> MagicMock:
    import asyncio

    async def _wait(tasks: list) -> None:
        for t in tasks:
            try:
                await asyncio.shield(t)
            except Exception:
                pass

    ctx = MagicMock()
    ctx.session = MagicMock()
    ctx.session.say.return_value.interrupted = False
    ctx.speech_handle = MagicMock()
    ctx.speech_handle.interrupted = False
    ctx.speech_handle.wait_if_not_interrupted = _wait
    return ctx


def _make_sub_agent_result(text: str):
    from core.llm import LLMCallResult

    return LLMCallResult(
        text=text,
        model="llm/test",
        input_tokens=10,
        output_tokens=5,
        duration_ms=10.0,
    )


@pytest.mark.asyncio
async def test_drilldown_content_id_round_trips_through_extraction() -> None:
    """The content_id the LLM passes to fetch_subscription_item is the exact
    string that appears in the extraction output, so a follow-up
    `ask_about_content` call can use it without rewriting."""
    raw_url = "https://example.com/article?utm_source=tldr"
    source = "tldr_data"
    content_id = make_subscription_content_id(source, raw_url)
    body = "x" * 1500

    stub = MagicMock()
    stub.content_md = ""
    stub.title = ""
    stub.author = ""
    stub.content_date = None
    stub.newsletter_id = None
    stub.url = raw_url
    stub.source_key = source

    with (
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {source: {"type": "email_listing", "type_attrs": {"query": "from:x"}}},
        ),
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch(
            "knowledge.fetcher.fetch_and_cache",
            return_value=body,
        ),
        patch(
            "core.llm.call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Extracted."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), content_id=content_id
        )

    assert result is not None
    assert f"[content_id: {content_id}]" in result, (
        f"emitted content_id should match the caller's id; got result starting with "
        f"{result[:120]!r}"
    )


@pytest.mark.asyncio
async def test_fetch_subscription_item_unknown_id_returns_resolve_message() -> None:
    """LLM hands an id that doesn't exist in corpus — tool returns a graceful
    "Couldn't resolve" message instead of crashing, without touching the
    fetcher or extractor."""
    content_id = "tldr_data::https://example.com/never-listed"

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=None,
        ),
        patch("knowledge.fetcher.fetch_and_cache") as mock_fetch,
        patch("core.llm.call", new_callable=AsyncMock) as mock_llm,
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), content_id=content_id
        )

    assert result is not None
    assert content_id in result
    assert "stale" in result.lower() or "couldn't resolve" in result.lower()
    mock_fetch.assert_not_called()
    mock_llm.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_subscription_item_stub_missing_url_returns_resolve_message() -> None:
    """Stub row exists but its `url` is empty — treat as stale (the listing that
    wrote the stub didn't persist a URL, so we can't drill down)."""
    content_id = "tldr_data::https://example.com/article"
    stub = MagicMock()
    stub.url = ""
    stub.source_key = "tldr_data"
    stub.content_md = ""

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch("knowledge.fetcher.fetch_and_cache") as mock_fetch,
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), content_id=content_id
        )

    assert result is not None
    assert content_id in result
    assert "stale" in result.lower() or "couldn't resolve" in result.lower()
    mock_fetch.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_subscription_item_orphaned_source_returns_resolve_message() -> None:
    """Stub points at a `source_key` that's no longer in SUBSCRIPTIONS (the
    source was removed from config since the stub was written). Surface a
    "no longer configured" message and skip the fetch."""
    content_id = "retired_source::https://example.com/article"
    stub = MagicMock()
    stub.url = "https://example.com/article"
    stub.source_key = "retired_source"
    stub.content_md = ""

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {},
            clear=True,
        ),
        patch("knowledge.fetcher.fetch_and_cache") as mock_fetch,
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), content_id=content_id
        )

    assert result is not None
    assert content_id in result
    assert "no longer configured" in result.lower()
    mock_fetch.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_subscription_speaks_filler_once_per_turn() -> None:
    ctx = _make_context()
    with (
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "rss_src": {
                    "type": "rss_podcast",
                    "type_attrs": {"feed_url": "https://x"},
                    "label": "RSS",
                }
            },
        ),
        patch(
            "agent.tools.subscriptions.subscriptions.fetch_rss_subscription",
            new_callable=AsyncMock,
            return_value="ok",
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription

        await fetch_subscription._func(ctx, source="rss_src", page=1)
        second = await fetch_subscription._func(ctx, source="rss_src", page=2)

    ctx.session.say.assert_called_once_with("Fetching from RSS now.")
    assert "ok" in second
