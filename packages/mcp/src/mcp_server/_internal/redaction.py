"""PII redaction for MCP egress (transcripts, etc.).

Reuses regex detectors from eval.session_scores.pii.check_pii_leakage() — same patterns,
same example-domain ignore list — but replaces matches with typed
[REDACTED:*] placeholders instead of just reporting them.
"""

import re

from eval.session_scores.pii import (
    _CREDIT_CARD_RE,
    _EMAIL_IGNORE,
    _EMAIL_RE,
    _PHONE_RE,
    _SSN_RE,
)


def redact(text: str) -> tuple[str, int]:
    """Replace PII matches in text with typed placeholders.

    Returns (cleaned_text, redaction_count).
    """
    if not text:
        return text, 0

    count = 0

    def _replace_email(match: "re.Match[str]") -> str:
        nonlocal count
        domain = match.group().split("@")[1].lower()
        if domain in _EMAIL_IGNORE:
            return match.group()
        count += 1
        return "[REDACTED:email]"

    def _replace_phone(match: "re.Match[str]") -> str:
        nonlocal count
        count += 1
        return "[REDACTED:phone]"

    def _replace_ssn(match: "re.Match[str]") -> str:
        nonlocal count
        count += 1
        return "[REDACTED:ssn]"

    def _replace_cc(match: "re.Match[str]") -> str:
        nonlocal count
        count += 1
        return "[REDACTED:cc]"

    cleaned = _EMAIL_RE.sub(_replace_email, text)
    cleaned = _PHONE_RE.sub(_replace_phone, cleaned)
    cleaned = _SSN_RE.sub(_replace_ssn, cleaned)
    cleaned = _CREDIT_CARD_RE.sub(_replace_cc, cleaned)
    return cleaned, count
