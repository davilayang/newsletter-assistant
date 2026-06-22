"""Email fetchers fail-soft on Gmail SDK + parser exceptions.

Mirrors the RSS/YouTube convention: a transient failure returns a
user-facing string, never raises ToolError. Programmer/config errors
(unknown source key) still raise — those are not transient."""

from unittest.mock import MagicMock, patch

import pytest

from livekit.agents import ToolError


def _make_httperror(status: int = 503, reason: str = "Service Unavailable"):
    from googleapiclient.errors import HttpError

    resp = MagicMock()
    resp.status = status
    resp.reason = reason
    return HttpError(resp=resp, content=b"upstream down")


@pytest.mark.asyncio
async def test_gmail_list_messages_httperror_returns_user_message() -> None:
    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            side_effect=_make_httperror(),
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
            when="latest",
        )

    assert isinstance(content, str)
    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()


@pytest.mark.asyncio
async def test_gmail_get_message_httperror_returns_user_message() -> None:
    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            side_effect=_make_httperror(),
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
        )

    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()


@pytest.mark.asyncio
async def test_missing_html_body_returns_user_message() -> None:
    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            return_value=None,
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_content",
            return_value={"received_at": "", "subject": "x"},
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
        )

    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()


@pytest.mark.asyncio
async def test_html_parse_failure_returns_user_message() -> None:
    def _parser_blows_up(_html):
        raise RuntimeError("parser exploded")

    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            return_value="<html/>",
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_content",
            return_value={"received_at": "", "subject": "x"},
        ),
        patch.dict(
            "agent.subscriptions.from_email._LISTING_PARSERS",
            {"medium": _parser_blows_up},
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
        )

    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()


@pytest.mark.asyncio
async def test_listing_parser_returns_empty_returns_user_message() -> None:
    """Empty listings used to raise ToolError (line 183) — now fail-soft."""
    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            return_value="<html/>",
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_content",
            return_value={"received_at": "", "subject": "x"},
        ),
        patch.dict(
            "agent.subscriptions.from_email._LISTING_PARSERS",
            {"medium": lambda _h: []},
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
        )

    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()


@pytest.mark.asyncio
async def test_email_content_parse_failure_returns_user_message() -> None:
    """email_content path with empty parsed content used to raise ToolError
    (line 279) — now fail-soft."""

    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            return_value="<html/>",
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_content",
            return_value={
                "received_at": "Mon 01 Jan 2024 10:00 UTC",
                "subject": "x",
                "body": "",
            },
        ),
        patch(
            "agent.subscriptions.from_email.extract_web_view_url",
            return_value=None,
        ),
        patch(
            "agent.subscriptions.from_email.parse_the_batch_html",
            return_value="",
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "the_batch",
            {"type": "email_content", "type_attrs": {"query": "from:thebatch"}},
        )

    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()


@pytest.mark.asyncio
async def test_gmail_auth_revoked_returns_user_message() -> None:
    """Dead/expired OAuth token (GmailAuthRevoked) is transient-from-the-user's-
    view: fail-soft with a re-auth hint instead of crashing the session."""
    from core.gmail.client import GmailAuthRevoked

    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            side_effect=GmailAuthRevoked("token dead"),
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
            when="latest",
        )

    assert isinstance(content, str)
    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()
    assert "re-auth" in content.lower()


@pytest.mark.asyncio
async def test_gmail_auth_revoked_on_get_returns_user_message() -> None:
    """Token can die between list and get — the get-stage catch also fail-softs."""
    from core.gmail.client import GmailAuthRevoked

    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            side_effect=GmailAuthRevoked("token dead mid-flight"),
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        content, content_id = await fetch_email_subscription(
            "medium",
            {"type": "email_listing", "type_attrs": {"query": "from:medium"}},
        )

    assert content_id is None
    assert "couldn't" in content.lower() or "could not" in content.lower()
    assert "re-auth" in content.lower()


@pytest.mark.asyncio
async def test_unknown_source_still_raises() -> None:
    """Programmer error (unknown source key in SUBSCRIPTIONS) is not transient —
    it still surfaces as a ToolError so the bug is loud."""
    with (
        patch(
            "agent.subscriptions.from_email.gmail_ops.list_messages",
            return_value=[{"id": "msg1"}],
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_html_body",
            return_value="<html/>",
        ),
        patch(
            "agent.subscriptions.from_email.gmail_ops.get_message_content",
            return_value={"received_at": "", "subject": "x"},
        ),
        patch.dict(
            "agent.subscriptions.from_email.SUBSCRIPTIONS",
            clear=True,
        ),
    ):
        from agent.subscriptions import fetch_email_subscription

        with pytest.raises((ToolError, KeyError)):
            await fetch_email_subscription(
                "ghost_source",
                {"type": "email_listing", "type_attrs": {"query": "x"}},
            )
