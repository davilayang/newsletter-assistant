from datetime import date

import pytest

from frontend.ui_helpers import parse_flexible_date


@pytest.mark.parametrize(
    "input_str, expected",
    [
        # ISO format (baseline)
        ("2025-11-28", date(2025, 11, 28)),
        ("2025-01-01", date(2025, 1, 1)),
        # US natural
        ("Nov 28, 2025", date(2025, 11, 28)),
        ("January 1, 2025", date(2025, 1, 1)),
        # Slash formats
        ("11/28/2025", date(2025, 11, 28)),
        ("2025/11/28", date(2025, 11, 28)),
        # Dot format
        ("2025.11.28", date(2025, 11, 28)),
        # Dashed with month name
        ("28-Nov-2025", date(2025, 11, 28)),
        # Compact
        ("20251128", date(2025, 11, 28)),
    ],
)
def test_valid_formats(input_str: str, expected: date) -> None:
    assert parse_flexible_date(input_str) == expected


@pytest.mark.parametrize("input_str", [None, "", "   "])
def test_empty_returns_none(input_str: str | None) -> None:
    assert parse_flexible_date(input_str) is None


@pytest.mark.parametrize("input_str", ["not-a-date", "abc123", "99/99/9999"])
def test_invalid_raises_value_error(input_str: str) -> None:
    with pytest.raises((ValueError, OverflowError)):
        parse_flexible_date(input_str)
