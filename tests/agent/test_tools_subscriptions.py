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
    from agent.sub_agent import SubAgentResult

    return SubAgentResult(
        text=text,
        model="sub_agent/test",
        input_tokens=10,
        output_tokens=5,
        duration_ms=10.0,
    )


@pytest.mark.asyncio
async def test_drilldown_content_id_matches_stored_row() -> None:
    """fetch_subscription_item emits a content_id matching what fetch_and_cache
    writes — i.e. derived from the *normalised* URL, not the raw caller URL."""
    url = "https://example.com/article?utm_source=tldr"
    source = "tldr_data"
    body = "x" * 1500
    captured = {}

    def fake_fetch(u, *, tiers, **kwargs):
        captured["content_id"] = kwargs.get("source_key")
        return body

    with (
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {source: {"type": "email_listing", "type_attrs": {"query": "from:x"}}},
        ),
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=None,
        ),
        patch(
            "knowledge.fetcher.fetch_and_cache",
            side_effect=fake_fetch,
        ),
        patch(
            "agent.sub_agent.sub_agent_call",
            new_callable=AsyncMock,
            return_value=_make_sub_agent_result("Extracted."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(), url=url, source=source
        )

    assert result is not None
    expected_cid = make_subscription_content_id(source, url)
    assert f"[content_id: {expected_cid}]" in result, (
        f"emitted content_id should be normalised; got result starting with "
        f"{result[:120]!r}"
    )
