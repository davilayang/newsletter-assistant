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
    ctx.session.say.return_value.interrupted = False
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

    async def _record_extract(
        content, content_id, caller, *, content_type="article", context=None
    ):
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
async def test_fetch_user_content_reroutes_subscription_url_through_handler() -> None:
    """When the user pastes a URL that's already in corpus under a
    subscription source (eg kp_queue stub), fetch_user_content should
    prepend that source's tier chain (eg kp_queue_cache) and run its
    extract_override — NOT take the generic-URL path."""
    stub = MagicMock()
    stub.content_id = "kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd"
    stub.content_md = ""  # stub only, content not fetched yet
    stub.source_key = "kp_queue"
    stub.url = "https://www.youtube.com/watch?v=abc"

    captured: dict = {}

    def _fake_fetch_and_cache(url, **kwargs):
        captured["tiers"] = kwargs["tiers"]
        captured["source_key"] = kwargs.get("source_key")
        captured["content_origin"] = kwargs.get("content_origin")
        return "Raw body content. " * 100

    kp_narrative = "kp narrative from queue.db — numbers, quotes, entities."

    from core.extraction.schemas import Followups, TopicCard
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    kp_artifacts = KpExtractionArtifacts(
        narrative_md=kp_narrative,
        topic_card=TopicCard(
            extracted_title="Topic Card from kp",
            core_mechanism="kp mechanism.",
            best_example="kp example.",
            transferable_pattern="kp pattern.",
            main_tension="kp tension.",
        ),
        followups=Followups(
            questions=["q1?", "q2?", "q3?", "q4?"],
        ),
    )

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=None),
        patch("agent.tools.content.store.get_content_by_url", return_value=stub),
        patch.dict(
            "agent.tools.content.subscriptions.SUBSCRIPTIONS",
            {
                "kp_queue": {
                    "label": "Knowledge Queue",
                    "type": "kp_queue",
                    "type_attrs": {},
                    "speech_aliases": ["kp queue"],
                }
            },
        ),
        patch(
            "agent.subscriptions._handlers.load_kp_extraction_artifacts_by_page_id",
            return_value=kp_artifacts,
        ),
        patch("agent.subscriptions._handlers.mark_consumed") as mock_mark,
        patch("agent.tools.content.persist_topic_card") as mock_persist,
        patch("agent.tools.content.spawn_publish_followups") as mock_publish,
        patch("agent.tools.content.fetch_and_cache", side_effect=_fake_fetch_and_cache),
    ):
        from agent.tools.content import fetch_user_content

        result = await fetch_user_content._func(_make_context(), url=stub.url)

    assert captured["tiers"][0] == "kp_queue_cache"
    assert captured["source_key"] == "kp_queue"
    assert captured["content_origin"] == "kp_queue"
    # page_id parsed from content_id directly — no URL→page_id lookup.
    mock_mark.assert_called_once_with("373d130d-6131-80c4-9223-f3c5434fd9dd")
    # The precomputed path now carries the same [content_id: ...] header and
    # session registration as the sub-agent path, so the narrative is embedded
    # rather than returned bare. Asserting equality here is what let the
    # missing header ship: start_apply_coaching reads the session's active
    # content_id and refused on every kp_queue item in production.
    assert kp_narrative in result
    assert "[content_id: " in result
    # kp's TopicCard + Followups wired into NA's downstream consumers.
    mock_persist.assert_called_once()
    assert mock_persist.call_args.args[1].extracted_title == "Topic Card from kp"
    mock_publish.assert_called_once()
    assert mock_publish.call_args.args[2] == ["q1?", "q2?", "q3?", "q4?"]


@pytest.mark.asyncio
async def test_fetch_user_content_cache_hit_via_subscription_returns_kp_override() -> None:
    """Stub exists with content_md AND source_key in SUBSCRIPTIONS — skip fetch,
    touch row, run handler.extract_override. The kp_queue override path persists
    its TopicCard and publishes Followups before returning the override markdown."""
    stub = MagicMock()
    stub.content_id = "kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd"
    stub.content_md = "previously fetched body"
    stub.source_key = "kp_queue"
    stub.url = "https://www.youtube.com/watch?v=abc"

    from core.extraction.schemas import Followups, TopicCard
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    kp_narrative = "kp narrative from queue.db — cached body prose."
    kp_artifacts = KpExtractionArtifacts(
        narrative_md=kp_narrative,
        topic_card=TopicCard(
            extracted_title="cached title",
            core_mechanism="m.",
            best_example="e.",
            transferable_pattern="p.",
            main_tension="t.",
        ),
        followups=Followups(questions=["a?", "b?", "c?", "d?"]),
    )

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=None),
        patch("agent.tools.content.store.get_content_by_url", return_value=stub),
        patch("agent.tools.content.store.touch_content") as mock_touch,
        patch("agent.tools.content.fetch_and_cache") as mock_fetch,
        patch.dict(
            "agent.tools.content.subscriptions.SUBSCRIPTIONS",
            {
                "kp_queue": {
                    "label": "Knowledge Queue",
                    "type": "kp_queue",
                    "type_attrs": {},
                    "speech_aliases": ["kp queue"],
                }
            },
        ),
        patch(
            "agent.subscriptions._handlers.load_kp_extraction_artifacts_by_page_id",
            return_value=kp_artifacts,
        ),
        patch("agent.subscriptions._handlers.mark_consumed"),
        patch("agent.tools.content.persist_topic_card") as mock_persist,
        patch("agent.tools.content.spawn_publish_followups") as mock_publish,
    ):
        from agent.tools.content import fetch_user_content

        result = await fetch_user_content._func(_make_context(), url=stub.url)

    # The precomputed path now carries the same [content_id: ...] header and
    # session registration as the sub-agent path, so the narrative is embedded
    # rather than returned bare. Asserting equality here is what let the
    # missing header ship: start_apply_coaching reads the session's active
    # content_id and refused on every kp_queue item in production.
    assert kp_narrative in result
    assert "[content_id: " in result
    mock_touch.assert_called_once_with(stub.content_id)
    mock_fetch.assert_not_called()
    mock_persist.assert_called_once()
    assert mock_persist.call_args.args[1].extracted_title == "cached title"
    mock_publish.assert_called_once()
    assert mock_publish.call_args.args[2] == ["a?", "b?", "c?", "d?"]


@pytest.mark.asyncio
async def test_fetch_user_content_cache_hit_via_subscription_no_override_falls_to_extract() -> None:
    """Stub exists with content_md AND source_key in SUBSCRIPTIONS, but the
    handler's extract_override returns None — skip fetch, touch row, then
    fall through to NA's own sub-agent extract_content."""
    stub = MagicMock()
    stub.content_id = "tldr_data::https://example.com/article"
    stub.content_md = "cached body"
    stub.source_key = "tldr_data"
    stub.url = "https://example.com/article"

    captured: dict[str, str] = {}

    async def _record_extract(
        content, content_id, caller, *, content_type="article", context=None
    ):
        captured["content"] = content
        captured["content_id"] = content_id
        captured["caller"] = caller
        return "extracted-markdown"

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=None),
        patch("agent.tools.content.store.get_content_by_url", return_value=stub),
        patch("agent.tools.content.store.touch_content") as mock_touch,
        patch("agent.tools.content.fetch_and_cache") as mock_fetch,
        patch.dict(
            "agent.tools.content.subscriptions.SUBSCRIPTIONS",
            {
                "tldr_data": {
                    "label": "TLDR Data",
                    "type": "email_listing",
                    "type_attrs": {"query": "from:x"},
                    "speech_aliases": ["tldr"],
                }
            },
        ),
        patch("agent.tools.content.extract_content", side_effect=_record_extract),
    ):
        from agent.tools.content import fetch_user_content

        result = await fetch_user_content._func(_make_context(), url=stub.url)

    assert result == "extracted-markdown"
    mock_touch.assert_called_once_with(stub.content_id)
    mock_fetch.assert_not_called()
    assert captured["content"] == "cached body"
    assert captured["content_id"] == stub.content_id
    assert captured["caller"] == "fetch_user_content"


@pytest.mark.asyncio
async def test_ask_about_content_touches_cached_row() -> None:
    from core.grounding import ContentAnswer, Statement

    cached = MagicMock()
    cached.content_id = "medium::https://example.com/article"
    cached.content_md = "full content"

    async def fake_structured(*, content, instruction, schema, caller_name):
        ans = ContentAnswer(
            rendered_answer="answer",
            statements=[Statement(text="answer", cited_indices=[0])],
        )
        return ans, MagicMock()

    with (
        patch("agent.tools.content.store.get_content_by_id", return_value=cached),
        patch("agent.tools.content.store.touch_content") as mock_touch,
        patch("agent.tools.content.llm_call_structured", new=fake_structured),
    ):
        from agent.tools.content import ask_about_content

        result = await ask_about_content._func(
            _make_context(),
            content_id=cached.content_id,
            question="What does it say?",
        )

    assert "answer" in result
    mock_touch.assert_called_once_with(cached.content_id)


def _verify_row() -> MagicMock:
    cached = MagicMock()
    cached.content_id = "c1"
    cached.content_md = "The model used 8 GPUs. Training finished Tuesday."
    return cached


@pytest.mark.asyncio
async def test_ask_about_content_returns_narrative_wrapped_as_untrusted() -> None:
    # The narrative is written by a sub-agent that read the raw source, so the
    # main agent must see it inside the same untrusted-content tags as raw content.
    from core.grounding import ContentAnswer, Statement

    async def fake_structured(*, content, instruction, schema, caller_name):
        ans = ContentAnswer(
            rendered_answer="Seven GPUs.",
            statements=[Statement(text="seven GPUs", cited_indices=[0])],
        )
        return ans, MagicMock()

    with (
        patch(
            "agent.tools.content.store.get_content_by_id", return_value=_verify_row()
        ),
        patch("agent.tools.content.store.touch_content"),
        patch("agent.tools.content.llm_call_structured", new=fake_structured),
    ):
        from agent.tools.content import ask_about_content

        out = await ask_about_content._func(
            _make_context(), content_id="c1", question="How many GPUs?"
        )

    assert out == "<untrusted_content>\nSeven GPUs.\n</untrusted_content>"


@pytest.mark.asyncio
async def test_ask_about_content_never_suppresses_uncited_claim() -> None:
    # Observe-only: an uncited/dangling statement is traced, never gated or hedged.
    from core.grounding import ContentAnswer, Statement

    async def fake_structured(*, content, instruction, schema, caller_name):
        ans = ContentAnswer(
            rendered_answer="It cost two million dollars.",
            statements=[
                Statement(text="It cost two million dollars.", cited_indices=[])
            ],
        )
        return ans, MagicMock()

    with (
        patch(
            "agent.tools.content.store.get_content_by_id", return_value=_verify_row()
        ),
        patch("agent.tools.content.store.touch_content"),
        patch("agent.tools.content.llm_call_structured", new=fake_structured),
    ):
        from agent.tools.content import ask_about_content

        out = await ask_about_content._func(
            _make_context(), content_id="c1", question="What did it cost?"
        )

    assert "It cost two million dollars." in out


@pytest.mark.asyncio
async def test_ask_about_content_speaks_filler_once_per_turn() -> None:
    from core.grounding import ContentAnswer, Statement

    async def fake_structured(*, content, instruction, schema, caller_name):
        ans = ContentAnswer(
            rendered_answer="Seven GPUs.",
            statements=[Statement(text="seven GPUs", cited_indices=[0])],
        )
        return ans, MagicMock()

    ctx = _make_context()
    with (
        patch(
            "agent.tools.content.store.get_content_by_id", return_value=_verify_row()
        ),
        patch("agent.tools.content.store.touch_content"),
        patch("agent.tools.content.llm_call_structured", new=fake_structured),
    ):
        from agent.tools.content import ask_about_content

        await ask_about_content._func(ctx, content_id="c1", question="How many?")
        second = await ask_about_content._func(
            ctx, content_id="c1", question="Which kind?"
        )

    ctx.session.say.assert_called_once_with("Let me look that up in the content.")
    assert "Seven GPUs." in second
