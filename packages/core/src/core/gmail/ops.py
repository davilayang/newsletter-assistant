# src/core/gmail/ops.py
# Gmail read operations: list inbox + extract message bodies (plain/HTML).

import base64
import re

from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import Any

from .client import get_gmail_service


def _decode_payload(part: EmailMessage) -> str:
    """Best-effort decode of an `EmailMessage` payload to text. Returns
    empty string when payload is absent or not bytes. Used as the
    fallback when `part.get_content()` raises on weird encodings."""
    payload = part.get_payload(decode=True)
    if isinstance(payload, bytes):
        return payload.decode(errors="ignore")
    return ""


def _parse_headers(email_message: EmailMessage) -> dict[str, str]:
    def _h(name: str) -> str:
        v = email_message.get(name)
        return str(v) if v is not None else ""

    return {
        "from": _h("From"),
        "subject": _h("Subject"),
    }


def _extract_best_body_text(email_message: EmailMessage) -> str | None:
    """
    Prefer text/plain (non-attachment). If not present, use text/html converted to text.
    """
    plain = None
    html = None

    if email_message.is_multipart():
        for part in email_message.walk():
            ctype = part.get_content_type()
            disp = part.get_content_disposition()  # None, 'inline', 'attachment'
            if disp == "attachment":
                continue

            if ctype == "text/plain" and plain is None:
                try:
                    plain = part.get_content()
                except Exception:
                    # Some messages might have weird encodings
                    plain = _decode_payload(part)

            elif ctype == "text/html" and html is None:
                try:
                    html = part.get_content()
                except Exception:
                    html = _decode_payload(part)
    else:
        # Single-part message
        ctype = email_message.get_content_type()
        try:
            content = email_message.get_content()
        except Exception:
            content = _decode_payload(email_message)

        if ctype == "text/plain":
            plain = content
        elif ctype == "text/html":
            html = content
        else:
            plain = content  # fallback

    if plain and plain.strip():
        return plain.strip()

    if html and html.strip():
        text = re.sub(
            r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE
        )
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text if text else None

    return None


def _extract_html_body(email_message: EmailMessage) -> str | None:
    """Return the raw HTML body of an email, without stripping tags."""
    if email_message.is_multipart():
        for part in email_message.walk():
            if (
                part.get_content_type() == "text/html"
                and part.get_content_disposition() != "attachment"
            ):
                try:
                    return part.get_content()
                except Exception:
                    return _decode_payload(part)
    elif email_message.get_content_type() == "text/html":
        try:
            return email_message.get_content()
        except Exception:
            return _decode_payload(email_message)
    return None


# Gmail Operations


def list_messages(
    max_results: int = 5, query: str | None = None
) -> list[dict[str, Any]]:
    """List most recent messages in the inbox, optionally filtering by query.

    Gmail's `users().messages().list` returns dicts whose values aren't all
    guaranteed to be strings, so the return is `dict[str, Any]`.
    """
    # Non-interactive: callers run headless (voice agent). A dead token raises
    # GmailAuthRevoked instead of blocking on a browser login that can't happen.
    # First-time / re-auth goes through `python -m core.gmail.client` directly.
    service = get_gmail_service(interactive=False)
    result = (
        service.users()
        .messages()
        .list(userId="me", q=query, maxResults=max_results)
        .execute()
    )

    return result.get("messages", [])


def _fetch_raw(message_id: str) -> tuple[dict[str, Any], EmailMessage]:
    """Shared helper: fetch raw email and return (api_content, parsed_message)."""
    # Non-interactive: callers run headless (voice agent). A dead token raises
    # GmailAuthRevoked instead of blocking on a browser login that can't happen.
    # First-time / re-auth goes through `python -m core.gmail.client` directly.
    service = get_gmail_service(interactive=False)
    content = (
        service.users()
        .messages()
        .get(userId="me", id=message_id, format="raw")
        .execute()
    )
    raw_bytes = base64.urlsafe_b64decode(content["raw"])
    email_message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    return content, email_message  # type: ignore[return-value]


def get_message_content(message_id: str) -> dict[str, str]:
    """Get an email's metadata and plain-text content body."""
    content, email_message = _fetch_raw(message_id)
    headers = _parse_headers(email_message)
    body = _extract_best_body_text(email_message)

    internal_date_ms = content.get("internalDate")  # type: ignore
    if internal_date_ms:
        received_at = datetime.fromtimestamp(
            int(internal_date_ms) / 1000, tz=timezone.utc
        ).strftime("%a %d %b %Y %H:%M UTC")
    else:
        received_at = ""

    return {
        "id": content.get("id") or "",
        "thread_id": content.get("threadId") or "",
        "from": headers["from"],
        "subject": headers["subject"],
        "received_at": received_at,
        "snippet": content.get("snippet") or "",
        "body": body or "",
    }


def get_message_html_body(message_id: str) -> str | None:
    """Get the raw HTML body of an email, preserving tags for structured parsing."""
    _, email_message = _fetch_raw(message_id)
    return _extract_html_body(email_message)
