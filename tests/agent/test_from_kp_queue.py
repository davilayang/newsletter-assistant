# tests/agent/test_from_kp_queue.py
"""Unit tests for the kp_queue subscription source (Notion-facing surface).

Covers:
- fetch_kp_queue_subscription: Notion query happy path, topic filter,
  empty result, missing-env config error, Notion API failure.
- mark_consumed: writes the right Notion property; swallows API errors.
- tools/subscriptions.py kp_queue dispatch in both fetch_subscription
  (listing path) and fetch_subscription_item (kp_queue_cache tier prepend
  + Consumed write-back).

Cache-tier lookup (`knowledge.fetcher.kp_queue.fetch`) is tested
separately under `tests/knowledge/test_fetcher_kp_queue.py`.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

_NOTION_TOKEN = "secret_test"
_DS_ID = "ds-id"


@pytest.fixture
def kp_env(monkeypatch):
    """Populate the two kp_queue Notion settings on core.settings for the duration
    of one test, and clear the module-level Notion client cache so each
    test gets a fresh `NotionClient(...)` call (which `patch(NotionClient)`
    can intercept)."""
    from agent.subscriptions import from_kp_queue
    from core.config import Settings, settings

    # Fail on a missing field before touching `settings`: a failed setattr
    # on a pydantic Settings prints its repr, which carries live API keys.
    assert "notion_lookup_token" in Settings.model_fields
    monkeypatch.setattr(settings, "notion_lookup_token", _NOTION_TOKEN)
    monkeypatch.setattr(settings, "notion_queue_data_source_id", _DS_ID)
    monkeypatch.setattr(from_kp_queue._notion_queue, "_client", None)
    yield
    from_kp_queue._notion_queue._client = None


def _make_notion_page(
    *,
    page_id: str,
    name: str,
    url: str,
    author: str = "",
    content_type: str = "Article",
    canonical_url: str = "",
) -> dict:
    return {
        "id": page_id,
        "properties": {
            "Name": {"title": [{"plain_text": name}]},
            "URL": {"url": url},
            "Canonical URL": {
                "rich_text": [{"plain_text": canonical_url}] if canonical_url else []
            },
            "Author": {"rich_text": [{"plain_text": author}] if author else []},
            "Content Type": {"select": {"name": content_type}},
        },
    }


# ---------------------------------------------------------------------------
# fetch_kp_queue_subscription
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_returns_listing(kp_env):
    """Happy path: Notion query returns rows → numbered listing string +
    one upsert_content_stub call per item. Listing titles come from
    Notion `Name` — the user-given capture title — not kp's
    `extracted_title`. Users discover items by the name they put in
    Notion; listing should match that mental model."""
    pages = [
        _make_notion_page(
            page_id="p1",
            name="Article One",
            url="https://example.com/one",
            content_type="Article",
        ),
        _make_notion_page(
            page_id="p2",
            name="Paper Two",
            url="https://arxiv.org/abs/2605.00002",
            content_type="arXiv",
        ),
    ]

    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": pages}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ) as built,
        patch(
            "agent.subscriptions.from_kp_queue.store.upsert_content_stub"
        ) as mock_upsert,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue", max_results=10)

    assert built.call_args.kwargs["auth"] == _NOTION_TOKEN
    assert fake_client.data_sources.query.call_args.kwargs["data_source_id"] == _DS_ID
    assert "Article One" in result
    assert "Paper Two" in result
    assert "[arXiv]" in result
    assert mock_upsert.call_count == 2
    kwargs = mock_upsert.call_args_list[0].kwargs
    assert kwargs["content_origin"] == "kp_queue"
    assert kwargs["source_key"] == "kp_queue"
    assert kwargs["title"] == "Article One"


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_topic_filter(kp_env):
    """Topic filter is case-insensitive substring on the title."""
    pages = [
        _make_notion_page(page_id="p1", name="Apple paper", url="https://x/1"),
        _make_notion_page(page_id="p2", name="Banana paper", url="https://x/2"),
    ]
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": pages}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ),
        patch("agent.subscriptions.from_kp_queue.store.upsert_content_stub"),
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue", topic="apple")

    assert "Apple paper" in result
    assert "Banana paper" not in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_empty(kp_env):
    """Empty Notion response → user-facing 'no items' string."""
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": []}

    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue")

    assert "No kp_queue items found" in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_missing_env(monkeypatch):
    """Missing Notion env vars → config-error string, no Notion call."""
    from core.config import Settings, settings

    assert "notion_lookup_token" in Settings.model_fields
    monkeypatch.setattr(settings, "notion_lookup_token", "")
    monkeypatch.setattr(settings, "notion_queue_data_source_id", "")

    from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

    result = await fetch_kp_queue_subscription("kp_queue")
    assert "not configured" in result
    assert "NOTION_LOOKUP_TOKEN" in result
    assert "NOTION_QUEUE_DB_ID" not in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_api_error(kp_env):
    """Notion HTTP error → user-facing failure string (matches RSS/YouTube
    error shape)."""
    fake_client = MagicMock()
    fake_client.data_sources.query.side_effect = httpx.ConnectError("boom")

    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue")

    assert "Couldn't reach" in result
    assert "kp_queue" in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_unexpected_error_is_caught(kp_env):
    """A schema shift / parser blow-up (ValueError, KeyError) must not
    crash the voice session — broadened catch surfaces a user-facing
    string instead."""
    fake_client = MagicMock()
    fake_client.data_sources.query.side_effect = KeyError("results")

    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        result = await fetch_kp_queue_subscription("kp_queue")

    assert "Something's off" in result
    assert "kp_queue" in result


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_uses_native_status_filter(kp_env):
    """Notion `Status` is a native status property, not a select — must
    match kp's filter shape. Wrong type would return zero rows in prod."""
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": []}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ),
        patch("agent.subscriptions.from_kp_queue.store.upsert_content_stub"),
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        await fetch_kp_queue_subscription("kp_queue")

    call_filter = fake_client.data_sources.query.call_args.kwargs["filter"]
    status_clause = next(c for c in call_filter["and"] if c["property"] == "Status")
    # `status` (native), not `select`. Drift here would silently break prod.
    assert "status" in status_clause
    assert "select" not in status_clause
    assert status_clause["status"]["equals"] == "Ready"


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_stubs_youtube_with_canonical_url(kp_env):
    """YouTube queue rows: the persisted stub URL must be kp's Notion
    `Canonical URL` (the www `/watch?v=` form), not the display `URL`
    (`youtu.be/<id>?si=...`). The `kp_queue_cache` lookup runs `normalize_url`,
    which strips the query off a `youtu.be` host — the result matches neither
    `queue_items.url` (keeps `?si=`) nor `canonical_url` (www form). Storing
    the canonical URL is what makes the later drilldown a cache HIT instead
    of a wasteful re-fetch + re-structure (~26s ollama per open in prod)."""
    canonical = "https://www.youtube.com/watch?v=vy7o1g2iHY8"

    pages = [
        _make_notion_page(
            page_id="372d130d-6131-8062-8471-dcc491bb4ae3",
            name="Some Talk",
            url="https://youtu.be/vy7o1g2iHY8?si=KNw9IPu3Da2KDR_q",
            content_type="YouTube",
            canonical_url=canonical,
        )
    ]
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": pages}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ),
        patch(
            "agent.subscriptions.from_kp_queue.store.upsert_content_stub"
        ) as mock_upsert,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        await fetch_kp_queue_subscription("kp_queue", max_results=10)

    assert mock_upsert.call_args.kwargs["url"] == canonical


@pytest.mark.asyncio
async def test_fetch_kp_queue_subscription_falls_back_to_display_url_when_no_canonical(
    kp_env,
):
    """No `Canonical URL` on the Notion row (kp hasn't triaged it yet) → stub
    keeps the display URL. Guards the common case where the two are equal
    anyway: behaviour is unchanged."""
    display_url = "https://example.com/post"

    pages = [
        _make_notion_page(
            page_id="p-no-canonical",
            name="Post",
            url=display_url,
            content_type="Article",
            canonical_url="",
        )
    ]
    fake_client = MagicMock()
    fake_client.data_sources.query.return_value = {"results": pages}

    with (
        patch(
            "agent.subscriptions.from_kp_queue.NotionClient",
            return_value=fake_client,
        ),
        patch(
            "agent.subscriptions.from_kp_queue.store.upsert_content_stub"
        ) as mock_upsert,
    ):
        from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription

        await fetch_kp_queue_subscription("kp_queue", max_results=10)

    assert mock_upsert.call_args.kwargs["url"] == display_url


# ---------------------------------------------------------------------------
# mark_consumed
# ---------------------------------------------------------------------------


def test_mark_consumed_writes_property(kp_env):
    fake_client = MagicMock()
    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import mark_consumed

        mark_consumed("page-A")

    fake_client.pages.update.assert_called_once_with(
        page_id="page-A", properties={"Consumed": {"checkbox": True}}
    )


def test_mark_consumed_swallows_errors(kp_env):
    """Notion outage → mark_consumed logs and returns; never raises."""
    fake_client = MagicMock()
    fake_client.pages.update.side_effect = httpx.ConnectError("boom")
    with patch(
        "agent.subscriptions.from_kp_queue.NotionClient",
        return_value=fake_client,
    ):
        from agent.subscriptions.from_kp_queue import mark_consumed

        # Should not raise.
        mark_consumed("page-A")


def test_mark_consumed_no_env_is_noop(monkeypatch):
    from agent.subscriptions import from_kp_queue
    from core.config import Settings, settings

    assert "notion_lookup_token" in Settings.model_fields
    monkeypatch.setattr(settings, "notion_lookup_token", "")
    monkeypatch.setattr(settings, "notion_queue_data_source_id", "")
    monkeypatch.setattr(from_kp_queue._notion_queue, "_client", None)

    with patch("agent.subscriptions.from_kp_queue.NotionClient") as mock_ctor:
        from_kp_queue.mark_consumed("page-A")

    # is_configured short-circuits before the SDK client is instantiated.
    mock_ctor.assert_not_called()


# ---------------------------------------------------------------------------
# tools/subscriptions.py dispatch
# ---------------------------------------------------------------------------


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


def _extract_result(text: str):
    """A `/v1/extract` response carrying only a narrative.

    Enough for the fall-through paths here, which care that NA ran its own
    extraction rather than reading kp's precomputed one. The topic card and
    follow-ups come back as named failures, which the agent tolerates.
    """
    from knowledge.fetcher.extract_client import ExtractResult

    return ExtractResult(
        payloads={"narrative": {"core_idea": text}},
        failures={
            "topic_card": "TASK_FAILED: not needed here",
            "followups": "TASK_FAILED: not needed here",
        },
        calls=[
            {
                "task": "narrative",
                "prompt_label": "narrative_v3",
                "prompt_sha256": "sha",
                "provider": "openai",
                "model": "llm/test",
                "tokens_in": 100,
                "tokens_out": 50,
                "cached_tokens": 0,
                "duration_ms": 100.0,
            }
        ],
    )


def _make_stub_row(*, url: str, source_key: str) -> MagicMock:
    """Stub ContentRow for fetch_subscription_item — empty content_md so
    the function takes the fetch path."""
    row = MagicMock()
    row.content_md = ""
    row.title = ""
    row.author = ""
    row.content_date = None
    row.newsletter_id = None
    row.url = url
    row.source_key = source_key
    return row


@pytest.mark.asyncio
async def test_fetch_subscription_dispatches_kp_queue():
    """fetch_subscription with type=kp_queue calls fetch_kp_queue_subscription
    (no queue_db_path arg — listing reads Notion via settings)."""
    with (
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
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
            "agent.tools.subscriptions.subscriptions.fetch_kp_queue_subscription",
            new_callable=AsyncMock,
            return_value="Latest 1 kp_queue items:\n\n1. Hello\n   https://x",
        ) as mock_fetch_listing,
    ):
        from agent.tools.subscriptions import fetch_subscription

        ctx = _make_context()
        result = await fetch_subscription._func(
            ctx, source="kp_queue", when="latest", topic=None
        )

    mock_fetch_listing.assert_awaited_once()
    args = mock_fetch_listing.call_args.args
    kwargs = mock_fetch_listing.call_args.kwargs
    assert args == ("kp_queue",)
    assert kwargs["topic"] is None
    assert "Hello" in result


@pytest.mark.asyncio
async def test_fetch_subscription_item_kp_queue_prepends_cache_tier_and_uses_kp_narrative():
    """kp_queue source: handler prepends 'kp_queue_cache' tier, runs
    post-fetch (Notion `Consumed=true`), and the agent receives kp's
    narrative via extract_override — NA's sub-agent extract is skipped
    entirely (no LLM call). Raw body is still the persisted content_md so
    ask_about_content can quote later."""
    captured: dict = {}

    def _fake_fetch_and_cache(url, **kwargs):
        captured["tiers"] = kwargs["tiers"]
        captured["content_origin"] = kwargs["content_origin"]
        captured["source_key"] = kwargs["source_key"]
        return "Raw body content from kp queue.db. " * 20

    kp_narrative = "kp narrative — Core idea, numbers, quotes, named entities."

    from core.extraction.schemas import Followups, TopicCard
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    kp_artifacts = KpExtractionArtifacts(
        narrative_md=kp_narrative,
        topic_card=TopicCard(
            extracted_title="kp Title",
            core_mechanism="kp summary.",
            best_example="kp specific example.",
            transferable_pattern="apply elsewhere.",
            main_tension="speed vs depth.",
        ),
        followups=Followups(
            questions=[
                "How does kp evaluate quality?",
                "What's the next step here?",
                "Which model produced this?",
                "Where does this generalise?",
            ]
        ),
    )

    stub = _make_stub_row(url="https://arxiv.org/abs/2605.00001", source_key="kp_queue")

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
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
        patch("agent.tools.subscriptions.persist_topic_card") as mock_persist,
        patch("agent.tools.subscriptions.spawn_publish_followups") as mock_publish,
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_fake_fetch_and_cache),
        patch("core.llm.call", new_callable=AsyncMock) as mock_llm,
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            content_id="kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd",
        )

    assert captured["tiers"][0] == "kp_queue_cache"
    # Arxiv is service-backed post-Phase-4; the orchestrator dispatches a
    # cache-miss to kp's fetcher service rather than cascading NA-local
    # arxiv/jina tiers, so no fallback tier names follow the cache tier.
    assert captured["tiers"][1:] == []
    assert captured["source_key"] == "kp_queue"
    assert captured["content_origin"] == "kp_queue"
    # mark_consumed now receives the page_id parsed from content_id directly,
    # no URL→page_id lookup roundtrip.
    mock_mark.assert_called_once_with("373d130d-6131-80c4-9223-f3c5434fd9dd")
    # extract_override returned kp's artifacts → sub-agent extract skipped.
    mock_llm.assert_not_called()
    # The precomputed path now carries the same [content_id: ...] header and
    # session registration as the sub-agent path, so the narrative is embedded
    # rather than returned bare. Asserting equality here is what let the
    # missing header ship: start_apply_coaching reads the session's active
    # content_id and refused on every kp_queue item in production.
    assert kp_narrative in result
    assert "[content_id: " in result
    # TopicCard mirrored into NA's corpus and chips published — same
    # downstream wiring as the sub-agent extraction path.
    mock_persist.assert_called_once()
    persisted_args = mock_persist.call_args.args
    assert persisted_args[0] == "kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd"
    assert persisted_args[1].extracted_title == "kp Title"
    mock_publish.assert_called_once()
    publish_args = mock_publish.call_args.args
    assert publish_args[1] == "kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd"
    assert len(publish_args[2]) == 4


@pytest.mark.asyncio
async def test_fetch_subscription_item_kp_queue_speaks_narrative_over_topic_card():
    """When kp's narrative is present, the agent speaks IT (the rich intro:
    numbers, quotes, entities) instead of the terse Topic Card — parity with
    NA's own sources. Topic Card is still persisted for next-turn injection."""

    def _fake_fetch_and_cache(url, **kwargs):
        return "Raw body content from kp queue.db. " * 20

    kp_narrative = (
        "Core idea: Benchling agents speed drug discovery 2x. "
        "Quote: 'quality answers go way up'. Named: FDA, IND, co-scientist."
    )

    from core.extraction.schemas import Followups, TopicCard
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    kp_artifacts = KpExtractionArtifacts(
        narrative_md=kp_narrative,
        topic_card=TopicCard(
            extracted_title="kp Title",
            core_mechanism="kp summary.",
            best_example="kp specific example.",
            transferable_pattern="apply elsewhere.",
            main_tension="speed vs depth.",
        ),
        followups=Followups(
            questions=["q1?", "q2?", "q3?", "q4?"],
        ),
    )

    stub = _make_stub_row(url="https://arxiv.org/abs/2605.00001", source_key="kp_queue")

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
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
        patch("agent.tools.subscriptions.persist_topic_card") as mock_persist,
        patch("agent.tools.subscriptions.spawn_publish_followups"),
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_fake_fetch_and_cache),
        patch("core.llm.call", new_callable=AsyncMock) as mock_llm,
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            content_id="kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd",
        )

    # Spoken intro is the narrative, not the Topic Card.
    # The precomputed path now carries the same [content_id: ...] header and
    # session registration as the sub-agent path, so the narrative is embedded
    # rather than returned bare. Asserting equality here is what let the
    # missing header ship: start_apply_coaching reads the session's active
    # content_id and refused on every kp_queue item in production.
    assert kp_narrative in result
    assert "[content_id: " in result
    mock_llm.assert_not_called()
    # Topic Card still mirrored into corpus for the next-turn injection.
    mock_persist.assert_called_once()
    assert mock_persist.call_args.args[1].extracted_title == "kp Title"


@pytest.mark.asyncio
async def test_fetch_subscription_item_returns_md_when_publish_followups_raises():
    """The chip publish runs as a background task — a publish failure must
    not break the tool return. Regression guard for `spawn_publish_followups`:
    if the inner coroutine raises after the tool has already returned, the
    exception stays on the orphaned task and never reaches the caller.
    """

    def _fake_fetch_and_cache(url, **kwargs):
        return "Raw body content. " * 20

    kp_narrative = "kp narrative — Core idea, numbers, quotes, named entities."

    from core.extraction.schemas import Followups, TopicCard
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    kp_artifacts = KpExtractionArtifacts(
        narrative_md=kp_narrative,
        topic_card=TopicCard(
            extracted_title="kp Title",
            core_mechanism="kp summary.",
            best_example="kp specific example.",
            transferable_pattern="apply elsewhere.",
            main_tension="speed vs depth.",
        ),
        followups=Followups(questions=["q1?", "q2?", "q3?", "q4?"]),
    )

    stub = _make_stub_row(url="https://arxiv.org/abs/2605.00001", source_key="kp_queue")

    async def _raising_publish(*_args, **_kwargs):
        raise RuntimeError("simulated publish failure")

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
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
        patch("agent.tools.subscriptions.persist_topic_card"),
        # Patch the inner coroutine that `spawn_publish_followups` wraps as a
        # task. The exception fires off the event loop; the caller never sees it.
        patch("agent.tools._common.publish_followups", side_effect=_raising_publish),
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_fake_fetch_and_cache),
        patch("core.llm.call", new_callable=AsyncMock),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            content_id="kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd",
        )

    # The precomputed path now carries the same [content_id: ...] header and
    # session registration as the sub-agent path, so the narrative is embedded
    # rather than returned bare. Asserting equality here is what let the
    # missing header ship: start_apply_coaching reads the session's active
    # content_id and refused on every kp_queue item in production.
    assert kp_narrative in result
    assert "[content_id: " in result


@pytest.mark.asyncio
async def test_fetch_subscription_item_kp_queue_extract_override_miss_falls_through():
    """When load_extraction_md returns None (e.g. cache miss + fallback
    fetch via Jina), the handler's extract_override yields and NA's
    standard sub-agent extract runs as usual."""

    def _fake_fetch_and_cache(url, **kwargs):
        # Long enough to clear extract_content's MIN_EXTRACTION_CHARS gate
        # so the sub-agent extract actually runs.
        return "Fetched body content. " * 300

    stub = _make_stub_row(url="https://arxiv.org/abs/2605.00001", source_key="kp_queue")

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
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
            return_value=None,  # no kp extraction → fall through
        ),
        patch("agent.subscriptions._handlers.mark_consumed"),
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_fake_fetch_and_cache),
        patch(
            "knowledge.fetcher.extract_client.extract_via_service",
            new_callable=AsyncMock,
            return_value=_extract_result("NA sub-agent summary."),
        ) as mock_extract,
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            content_id="kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd",
        )

    mock_extract.assert_called()  # live kp extraction ran
    assert result is not None


@pytest.mark.asyncio
async def test_fetch_subscription_item_non_kp_queue_does_not_prepend_cache_tier():
    """Non-kp_queue subscription drilldown: handler is the no-op default
    — no cache tier prepend, no post-fetch hook fires."""
    captured: dict = {}

    def _fake_fetch_and_cache(url, **kwargs):
        captured["tiers"] = kwargs["tiers"]
        return "Fetched body. " * 30

    stub = _make_stub_row(url="https://example.com/post", source_key="tldr_data")

    with (
        patch(
            "agent.tools.subscriptions.store.get_content_by_id",
            return_value=stub,
        ),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "tldr_data": {
                    "label": "TLDR Data",
                    "type": "email_listing",
                    "type_attrs": {"query": "from:tldr"},
                    "speech_aliases": ["TLDR"],
                }
            },
        ),
        patch("agent.subscriptions._handlers.mark_consumed") as mock_mark,
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_fake_fetch_and_cache),
        patch(
            "knowledge.fetcher.extract_client.extract_via_service",
            new_callable=AsyncMock,
            return_value=_extract_result("Summarised."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            _make_context(),
            content_id="tldr_data::https://example.com/post",
        )

    assert "kp_queue_cache" not in captured["tiers"]
    mock_mark.assert_not_called()
    assert result is not None


# ---------------------------------------------------------------------------
# Filler-reply suppression on fast (cache-HIT) drilldowns
#
# Production incident 2026-06-15 (Notion bug 380d130d…11b): when
# kp_queue_cache HIT lands in <1s, the "Fetching the content now." filler
# is useless and the extra SpeechHandle competing for the post-tool
# scheduling window correlates with a missed content-delivery LLM
# dispatch on consecutive drilldowns (~60% repro rate in session
# newsletter-ec3b4f18e8a7). Suppress the filler when fetch returns within
# the grace window — keep it for slow MISS-branch fetches where the user
# would otherwise hear seconds of silence.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_subscription_item_skips_filler_on_fast_cache_hit():
    """Fast fetch (kp_queue_cache HIT, returns ~instantly) must NOT fire the
    "Fetching the content now." filler. The filler is for user reassurance
    during multi-second fetches; on a sub-second cache HIT it's noise that
    plays AFTER the actual content has already been prepared, and it
    contends for the post-tool scheduling slot with the content-delivery
    reply."""

    def _fake_fetch_and_cache(url, **kwargs):
        return "Raw body content from kp queue.db. " * 20

    kp_narrative = "kp narrative — Core idea, numbers, quotes, named entities."

    from core.extraction.schemas import Followups, TopicCard
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    kp_artifacts = KpExtractionArtifacts(
        narrative_md=kp_narrative,
        topic_card=TopicCard(
            extracted_title="kp Title",
            core_mechanism="kp summary.",
            best_example="kp specific example.",
            transferable_pattern="apply elsewhere.",
            main_tension="speed vs depth.",
        ),
        followups=Followups(questions=["q1?", "q2?", "q3?", "q4?"]),
    )

    stub = _make_stub_row(url="https://arxiv.org/abs/2605.00001", source_key="kp_queue")
    ctx = _make_context()

    with (
        patch("agent.tools.subscriptions.store.get_content_by_id", return_value=stub),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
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
        patch("agent.tools.subscriptions.persist_topic_card"),
        patch("agent.tools.subscriptions.spawn_publish_followups"),
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_fake_fetch_and_cache),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            ctx,
            content_id="kp_queue::373d130d-6131-80c4-9223-f3c5434fd9dd",
        )

    # The precomputed path now carries the same [content_id: ...] header and
    # session registration as the sub-agent path, so the narrative is embedded
    # rather than returned bare. Asserting equality here is what let the
    # missing header ship: start_apply_coaching reads the session's active
    # content_id and refused on every kp_queue item in production.
    assert kp_narrative in result
    assert "[content_id: " in result

    # No filler — the fetch completed inside the grace window.
    say_texts = [call.args[0] for call in ctx.session.say.call_args_list]
    assert (
        "Fetching the content now." not in say_texts
    ), f"expected no filler on fast cache-HIT, got: {say_texts!r}"


@pytest.mark.asyncio
async def test_fetch_subscription_item_says_filler_on_slow_fetch():
    """Slow fetch (cache MISS) — the filler MUST still fire so the user
    knows the agent is working. The grace window must be short enough that
    a multi-second fetch is announced before the user assumes the agent
    has stalled."""
    import time

    def _slow_fetch_and_cache(url, **kwargs):
        # Blocks the executor thread, not the event loop — exceeds the
        # grace window so the filler should fire.
        time.sleep(0.6)
        return "Raw body content from slow fetch. " * 20

    stub = _make_stub_row(url="https://example.com/post", source_key="tldr_data")
    ctx = _make_context()

    with (
        patch("agent.tools.subscriptions.store.get_content_by_id", return_value=stub),
        patch.dict(
            "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
            {
                "tldr_data": {
                    "label": "TLDR Data",
                    "type": "email_listing",
                    "type_attrs": {"query": "from:tldr"},
                    "speech_aliases": ["TLDR"],
                }
            },
        ),
        patch("agent.subscriptions._handlers.mark_consumed"),
        patch("knowledge.fetcher.fetch_and_cache", side_effect=_slow_fetch_and_cache),
        patch(
            "knowledge.fetcher.extract_client.extract_via_service",
            new_callable=AsyncMock,
            return_value=_extract_result("Summarised."),
        ),
    ):
        from agent.tools.subscriptions import fetch_subscription_item

        result = await fetch_subscription_item._func(
            ctx,
            content_id="tldr_data::https://example.com/post",
        )

    assert result is not None

    # Slow fetch — filler fires exactly once (no duplicates).
    say_texts = [call.args[0] for call in ctx.session.say.call_args_list]
    filler_count = say_texts.count("Fetching the content now.")
    assert (
        filler_count == 1
    ), f"expected exactly one filler on slow fetch, got {filler_count}: {say_texts!r}"


def test_queue_stays_off_when_only_the_user_context_source_is_configured(
    monkeypatch,
):
    """The lookup token alone no longer implies the kp_queue source:
    a token set for the user-context data source must not switch on queue
    listing or write-back with an empty queue id."""
    from agent.subscriptions import from_kp_queue
    from core.config import Settings, settings

    # Fail on the missing field before touching `settings`: a failed setattr
    # on a pydantic Settings prints its repr, which carries live API keys.
    assert "notion_context_data_source_id" in Settings.model_fields
    monkeypatch.setattr(settings, "notion_lookup_token", _NOTION_TOKEN)
    monkeypatch.setattr(settings, "notion_queue_data_source_id", "")
    monkeypatch.setattr(settings, "notion_context_data_source_id", "ctx")

    assert from_kp_queue._notion_queue.is_configured is False
