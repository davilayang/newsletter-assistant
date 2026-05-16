"""Email listing-stub content_ids (line 211 in from_email.py) must be canonical.

Date-keyed identities for email_content rows (lines 124 and 295) are *not*
touched — they don't go through the URL helper."""

from datetime import date
from unittest.mock import patch

import pytest

from agent.subscriptions._identity import make_subscription_content_id
from knowledge.parsers.data_models import SubscriptionItemRef


@pytest.mark.asyncio
async def test_email_listing_stub_content_id_is_canonical() -> None:
    listings = [
        SubscriptionItemRef(
            url="https://example.com/article?utm_source=email",
            title="Tracked",
            author="A",
            snippet="snip",
        )
    ]
    captured: list[dict] = []

    def _capture(**kwargs):
        captured.append(kwargs)

    with (
        patch.dict(
            "agent.subscriptions.from_email._LISTING_PARSERS",
            {"medium": lambda _html: listings},
        ),
        patch(
            "agent.subscriptions.from_email.store.upsert_newsletter",
            return_value=42,
        ),
        patch(
            "agent.subscriptions.from_email.store.upsert_content_stub",
            side_effect=_capture,
        ),
    ):
        from agent.subscriptions.from_email import _fetch_email_listing

        await _fetch_email_listing(
            html="<irrelevant/>",
            source_key="medium",
            newsletter_date=date(2024, 1, 1),
            msg={"subject": "Subj"},
            cfg={"default_author": ""},
        )

    assert len(captured) == 1
    raw_url = listings[0].url
    expected = make_subscription_content_id("medium", raw_url)
    assert captured[0]["content_id"] == expected
