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
    # Listing-time content_id (normalised internally — utm strip).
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
