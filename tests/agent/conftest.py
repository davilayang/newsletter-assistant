# tests/agent/conftest.py
"""Shared fixtures for agent evaluation tests."""

import os

from pathlib import Path
from unittest.mock import MagicMock, patch

import jinja2
import pytest

# --- Load system prompt template ---
_PROMPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "agent"
    / "src"
    / "agent"
    / "prompts"
    / "main_agent.j2"
)
_PROMPT_TEMPLATE = jinja2.Template(_PROMPT_PATH.read_text())

# Newsletter names matching production config
_NEWSLETTER_NAMES = "medium, boring_cash_cow, the_batch, tldr, tldr_data"


@pytest.fixture
def system_prompt() -> str:
    """Rendered system prompt matching production."""
    return _PROMPT_TEMPLATE.render(NEWSLETTER_NAMES=_NEWSLETTER_NAMES)


@pytest.fixture
def all_tools() -> list:
    """All agent tools, imported with mocked-out heavy dependencies.

    We mock Gmail auth (which runs at import time in agent.py) and
    other I/O dependencies that aren't needed for schema extraction.
    """
    # Mock Gmail auth to prevent import-time credential check
    mock_service = MagicMock()
    with patch("core.gmail.client.get_gmail_service", return_value=mock_service):
        from agent.tools import (
            fetch_listing_article,
            fetch_newsletter,
            index_content,
            list_newsletters,
            read_user_article,
            recall,
            save_note,
            set_preference,
        )

    return [
        list_newsletters,
        fetch_newsletter,
        fetch_listing_article,
        read_user_article,
        save_note,
        index_content,
        recall,
        set_preference,
    ]


def pytest_configure(config):
    """Print eval model config when running eval tests."""
    # Only print when eval marker is selected
    markers = config.option.markexpr
    if markers and "eval" in markers:
        model = os.getenv("EVAL_MODEL", "gpt-4.1-mini")
        base_url = os.getenv("EVAL_BASE_URL", "(default)")
        api_key = os.getenv("EVAL_API_KEY") or os.getenv("OPENAI_API_KEY", "")
        key_hint = (
            f"{api_key[:8]}...{api_key[-4:]}" if len(api_key) > 12 else "(not set)"
        )
        print(f"\n  Eval config:")
        print(f"    model:    {model}")
        print(f"    base_url: {base_url}")
        print(f"    api_key:  {key_hint}")
        print()
