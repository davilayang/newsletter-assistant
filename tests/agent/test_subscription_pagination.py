# tests/agent/test_subscription_pagination.py
"""Pagination behaviour for fetch_*_subscription handlers.

Covers the `page` arg shape introduced in ai-plannings/2026-06-04_fetch-subscription-pagination.md:
- RSS / YouTube: client-side slice over the feed listing.
- kp_queue: client-side slice over Notion's first 100 rows (cap-edge admission).
- email: no-op redirect to the `when=` knob.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from knowledge.parsers.data_models import SubscriptionItemRef

_FETCH_FEED_PATCH_RSS = "agent.subscriptions.from_rss.fetch_feed"
_PARSE_RSS_PATCH = "agent.subscriptions.from_rss.parse_rss_feed"
_UPSERT_STUB_RSS = "agent.subscriptions.from_rss.store.upsert_content_stub"

_FETCH_FEED_PATCH_YT = "agent.subscriptions.from_youtube.fetch_feed"
_PARSE_YT_PATCH = "agent.subscriptions.from_youtube.parse_youtube_playlist_feed"
_UPSERT_STUB_YT = "agent.subscriptions.from_youtube.store.upsert_content_stub"


def _make_items(n: int, prefix: str = "Episode") -> list[SubscriptionItemRef]:
    return [
        SubscriptionItemRef(
            url=f"https://example.com/{i}",
            title=f"{prefix} {i:02d}",
            snippet="",
            author="",
        )
        for i in range(1, n + 1)
    ]


# ── RSS ─────────────────────────────────────────────────────────────────────


class TestRssPagination:
    @pytest.mark.asyncio
    async def test_page_2_returns_items_11_to_20(self):
        items = _make_items(25)
        with (
            patch(_FETCH_FEED_PATCH_RSS, return_value="<xml/>"),
            patch(_PARSE_RSS_PATCH, return_value=items),
            patch(_UPSERT_STUB_RSS),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(
                "test", "https://example.com/feed", page=2
            )

        # Page 2 contains items 11–20 only
        for i in range(11, 21):
            assert f"Episode {i:02d}" in listing
        assert "Episode 10" not in listing
        assert "Episode 21" not in listing
        # Header enumerates the range and signals more available — no page index
        assert "11" in listing and "20" in listing
        assert "more available" in listing
        assert "page" not in listing.lower()

    @pytest.mark.asyncio
    async def test_page_1_with_more_available_signals_continuation(self):
        items = _make_items(25)
        with (
            patch(_FETCH_FEED_PATCH_RSS, return_value="<xml/>"),
            patch(_PARSE_RSS_PATCH, return_value=items),
            patch(_UPSERT_STUB_RSS),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription("test", "https://example.com/feed")

        assert "more available" in listing
        assert "feed has 25" in listing
        assert "page" not in listing.lower()
        assert "Episode 01" in listing
        assert "Episode 10" in listing
        assert "Episode 11" not in listing

    @pytest.mark.asyncio
    async def test_single_page_uses_this_is_all(self):
        """When the feed fits in one page, the header reads 'this is all'."""
        items = _make_items(3)
        with (
            patch(_FETCH_FEED_PATCH_RSS, return_value="<xml/>"),
            patch(_PARSE_RSS_PATCH, return_value=items),
            patch(_UPSERT_STUB_RSS),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription("test", "https://example.com/feed")

        assert "this is all" in listing
        assert "page" not in listing.lower()  # no page index ever leaks into the header

    @pytest.mark.asyncio
    async def test_page_past_end_returns_boundary_message(self):
        items = _make_items(15)
        with (
            patch(_FETCH_FEED_PATCH_RSS, return_value="<xml/>"),
            patch(_PARSE_RSS_PATCH, return_value=items),
            patch(_UPSERT_STUB_RSS),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(
                "test", "https://example.com/feed", page=5
            )

        # Boundary message names the total and admits we're past the end
        assert "beyond" in listing.lower() or "no more" in listing.lower()
        assert "15" in listing

    @pytest.mark.asyncio
    async def test_topic_and_page_combine(self):
        """Topic filter is applied first, then pagination over the filtered set."""
        items = [
            SubscriptionItemRef(
                url=f"https://example.com/{i}",
                title=f"{'AI' if i % 2 == 0 else 'Other'} Episode {i:02d}",
            )
            for i in range(1, 31)
        ]
        with (
            patch(_FETCH_FEED_PATCH_RSS, return_value="<xml/>"),
            patch(_PARSE_RSS_PATCH, return_value=items),
            patch(_UPSERT_STUB_RSS),
        ):
            from agent.subscriptions import fetch_rss_subscription

            listing = await fetch_rss_subscription(
                "test", "https://example.com/feed", topic="ai", page=2
            )

        # 15 AI episodes total, page 2 = items 11–15
        # AI items are at positions 2,4,6,...,30 → titles AI Episode 02..30
        # Page 2 of AI-only set: 11th–15th AI episodes — also the last page
        ai_titles = [f"AI Episode {i:02d}" for i in [22, 24, 26, 28, 30]]
        for title in ai_titles:
            assert title in listing
        assert "this is all" in listing
        assert "page" not in listing.lower()

    @pytest.mark.asyncio
    async def test_page_persists_only_current_page_stubs(self):
        items = _make_items(25)
        stubs: list[dict] = []

        def _capture(**kwargs):
            stubs.append(kwargs)

        with (
            patch(_FETCH_FEED_PATCH_RSS, return_value="<xml/>"),
            patch(_PARSE_RSS_PATCH, return_value=items),
            patch(_UPSERT_STUB_RSS, side_effect=_capture),
        ):
            from agent.subscriptions import fetch_rss_subscription

            await fetch_rss_subscription("test", "https://example.com/feed", page=2)

        # Only the 10 items shown on page 2 get stubs
        assert len(stubs) == 10
        urls = {s["url"] for s in stubs}
        assert urls == {f"https://example.com/{i}" for i in range(11, 21)}


# ── YouTube ─────────────────────────────────────────────────────────────────


class TestYouTubePagination:
    @pytest.mark.asyncio
    async def test_page_2_returns_items_16_to_30(self):
        items = _make_items(30, prefix="Video")
        with (
            patch(_FETCH_FEED_PATCH_YT, return_value="<xml/>"),
            patch(_PARSE_YT_PATCH, return_value=items),
            patch(_UPSERT_STUB_YT),
        ):
            from agent.subscriptions import fetch_youtube_subscription

            listing = await fetch_youtube_subscription("test", "PLfake", page=2)

        # YouTube max_results default is 15; 30 items / 15 = 2 pages exactly,
        # so page 2 is the last page.
        for i in range(16, 31):
            assert f"Video {i:02d}" in listing
        assert "Video 15" not in listing
        assert "this is all" in listing
        assert "page" not in listing.lower()

    @pytest.mark.asyncio
    async def test_page_past_atom_feed_returns_boundary(self):
        """The YouTube atom feed is shallow (~15 items). page=2 over a 15-item
        feed is the boundary."""
        items = _make_items(15, prefix="Video")
        with (
            patch(_FETCH_FEED_PATCH_YT, return_value="<xml/>"),
            patch(_PARSE_YT_PATCH, return_value=items),
            patch(_UPSERT_STUB_YT),
        ):
            from agent.subscriptions import fetch_youtube_subscription

            listing = await fetch_youtube_subscription("test", "PLfake", page=2)

        assert "beyond" in listing.lower() or "no more" in listing.lower()


# ── kp_queue ────────────────────────────────────────────────────────────────


def _notion_page(page_id: str, title: str, url: str) -> dict:
    return {
        "id": page_id,
        "properties": {
            "Name": {"title": [{"plain_text": title}]},
            "URL": {"url": url},
            "Author": {"rich_text": []},
            "Content Type": {"select": None},
        },
    }


class TestKpQueuePagination:
    @pytest.mark.asyncio
    async def test_page_2_slices_notion_rows(self):
        pages = [
            _notion_page(f"row-{i:03d}", f"Item {i:02d}", f"https://example.com/{i}")
            for i in range(1, 21)
        ]
        client = MagicMock()
        client.is_configured = True
        client.list_ready.return_value = pages

        with (
            patch("agent.subscriptions.from_kp_queue._notion_queue", client),
            patch(
                "agent.subscriptions.from_kp_queue.lookup_extracted_titles",
                return_value={},
            ),
            patch("agent.subscriptions.from_kp_queue.store.upsert_content_stub"),
        ):
            from agent.subscriptions import fetch_kp_queue_subscription

            listing = await fetch_kp_queue_subscription("kp_queue", page=2)

        # Page 2 = items 11–20 from the Notion result — also the last page
        for i in range(11, 21):
            assert f"Item {i:02d}" in listing
        assert "Item 10" not in listing
        assert "this is all" in listing
        assert "page" not in listing.lower()

    @pytest.mark.asyncio
    async def test_at_notion_cap_admits_uncertain_total(self):
        """When Notion returns exactly 100 rows we can't know the true total;
        the header must not invent a 'pages' count."""
        pages = [
            _notion_page(f"r-{i:03d}", f"Item {i:03d}", f"https://e.com/{i}")
            for i in range(1, 101)  # exactly 100 rows = at the cap
        ]
        client = MagicMock()
        client.is_configured = True
        client.list_ready.return_value = pages

        with (
            patch("agent.subscriptions.from_kp_queue._notion_queue", client),
            patch(
                "agent.subscriptions.from_kp_queue.lookup_extracted_titles",
                return_value={},
            ),
            patch("agent.subscriptions.from_kp_queue.store.upsert_content_stub"),
        ):
            from agent.subscriptions import fetch_kp_queue_subscription

            listing = await fetch_kp_queue_subscription(
                "kp_queue", page=10  # last reachable page at max_results=10
            )

        # Must NOT claim a page-of-pages count (could be more beyond the cap)
        # and must NOT leak a page index of any form
        assert "page" not in listing.lower()
        # Must admit the cap
        assert "can't reach further" in listing or "cap" in listing.lower()

    @pytest.mark.asyncio
    async def test_topic_filter_shrinkage_yields_boundary_on_page_2(self):
        """When Notion's first page has 30 rows but topic filter drops them
        to 5, page=2 must return a boundary message, not a silent empty page."""
        pages = [
            _notion_page(
                f"r-{i:03d}",
                f"{'AI' if i in (1, 2, 3, 4, 5) else 'Other'} Item {i:02d}",
                f"https://e.com/{i}",
            )
            for i in range(1, 31)
        ]
        client = MagicMock()
        client.is_configured = True
        client.list_ready.return_value = pages

        with (
            patch("agent.subscriptions.from_kp_queue._notion_queue", client),
            patch(
                "agent.subscriptions.from_kp_queue.lookup_extracted_titles",
                return_value={},
            ),
            patch("agent.subscriptions.from_kp_queue.store.upsert_content_stub"),
        ):
            from agent.subscriptions import fetch_kp_queue_subscription

            listing = await fetch_kp_queue_subscription("kp_queue", topic="ai", page=2)

        # 5 AI items total — page 2 is beyond
        assert "beyond" in listing.lower() or "no more" in listing.lower()


# ── email (no-op redirect) ───────────────────────────────────────────────────


class TestEmailPaginationNoOp:
    @pytest.mark.asyncio
    async def test_page_2_returns_redirect_message(self):
        from agent.subscriptions import fetch_email_subscription

        cfg = {
            "type": "email_listing",
            "type_attrs": {"query": "from:foo"},
            "label": "Test",
        }
        result, content_id = await fetch_email_subscription("test", cfg, page=2)

        # No pagination on emails — redirect to the `when=` knob
        assert "when" in result.lower()
        assert content_id is None


# ── Tool-layer parity ────────────────────────────────────────────────────────


class TestFetchSubscriptionToolPageParity:
    """fetch_subscription must pass `page` through to every handler unmodified.
    Pins the kwarg path so a refactor can't silently drop the arg between
    the LiveKit tool layer and the source-specific handler."""

    @pytest.mark.asyncio
    async def test_page_passes_through_to_rss_handler(self):
        ctx = MagicMock()
        ctx.session = MagicMock()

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
            ) as mock_rss,
        ):
            from agent.tools.subscriptions import fetch_subscription

            await fetch_subscription._func(ctx, source="rss_src", page=3)

        assert mock_rss.await_args.kwargs["page"] == 3

    @pytest.mark.asyncio
    async def test_page_passes_through_to_youtube_handler(self):
        ctx = MagicMock()
        ctx.session = MagicMock()

        with (
            patch.dict(
                "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
                {
                    "yt_src": {
                        "type": "youtube_playlist",
                        "type_attrs": {"playlist_id": "PLfake"},
                        "label": "YT",
                    }
                },
            ),
            patch(
                "agent.tools.subscriptions.subscriptions.fetch_youtube_subscription",
                new_callable=AsyncMock,
                return_value="ok",
            ) as mock_yt,
        ):
            from agent.tools.subscriptions import fetch_subscription

            await fetch_subscription._func(ctx, source="yt_src", page=2)

        assert mock_yt.await_args.kwargs["page"] == 2

    @pytest.mark.asyncio
    async def test_page_passes_through_to_kp_queue_handler(self):
        ctx = MagicMock()
        ctx.session = MagicMock()

        with (
            patch.dict(
                "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
                {
                    "kp_queue": {
                        "type": "kp_queue",
                        "type_attrs": {},
                        "label": "KP",
                    }
                },
            ),
            patch(
                "agent.tools.subscriptions.subscriptions.fetch_kp_queue_subscription",
                new_callable=AsyncMock,
                return_value="ok",
            ) as mock_kp,
        ):
            from agent.tools.subscriptions import fetch_subscription

            await fetch_subscription._func(ctx, source="kp_queue", page=4)

        assert mock_kp.await_args.kwargs["page"] == 4

    @pytest.mark.asyncio
    async def test_page_passes_through_to_email_handler(self):
        ctx = MagicMock()
        ctx.session = MagicMock()

        with (
            patch.dict(
                "agent.tools.subscriptions.subscriptions.SUBSCRIPTIONS",
                {
                    "email_src": {
                        "type": "email_listing",
                        "type_attrs": {"query": "from:x"},
                        "label": "Email",
                    }
                },
            ),
            patch(
                "agent.tools.subscriptions.subscriptions.fetch_email_subscription",
                new_callable=AsyncMock,
                return_value=("msg", None),
            ) as mock_email,
        ):
            from agent.tools.subscriptions import fetch_subscription

            await fetch_subscription._func(ctx, source="email_src", page=2)

        assert mock_email.await_args.kwargs["page"] == 2
