from mcp_server._internal.redaction import redact


def test_redact_no_pii_returns_unchanged():
    text = "This is clean text with no sensitive data."
    clean, count = redact(text)
    assert clean == text
    assert count == 0


def test_redact_email():
    clean, count = redact("Contact me at jane.doe@acme.org for details.")
    assert "[REDACTED:email]" in clean
    assert "jane.doe@acme.org" not in clean
    assert count == 1


def test_redact_email_ignores_example_domains():
    text = "Use foo@example.com as a placeholder."
    clean, count = redact(text)
    assert clean == text
    assert count == 0


def test_redact_phone():
    clean, count = redact("Call me at (415) 555-1234 anytime.")
    assert "[REDACTED:phone]" in clean
    assert "555-1234" not in clean
    assert count == 1


def test_redact_ssn():
    clean, count = redact("My SSN is 123-45-6789.")
    assert "[REDACTED:ssn]" in clean
    assert count == 1


def test_redact_credit_card():
    clean, count = redact("Card: 4111 1111 1111 1111 expires soon.")
    assert "[REDACTED:cc]" in clean
    assert count == 1


def test_redact_multiple_kinds():
    text = "Email jane@acme.org, call 415-555-1234, SSN 123-45-6789."
    clean, count = redact(text)
    assert count == 3
    assert "jane@acme.org" not in clean
    assert "415-555-1234" not in clean
    assert "123-45-6789" not in clean
