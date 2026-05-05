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
_SUBSCRIPTION_NAMES = "medium, boring_cash_cow, the_batch, tldr, tldr_data"


@pytest.fixture
def system_prompt() -> str:
    """Rendered system prompt matching production."""
    return _PROMPT_TEMPLATE.render(SUBSCRIPTION_NAMES=_SUBSCRIPTION_NAMES)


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
            ask_about_content,
            fetch_listing_article,
            fetch_newsletter,
            fetch_user_content,
            index_content,
            list_newsletters,
            recall,
            save_note,
        )

    return [
        list_newsletters,
        fetch_newsletter,
        fetch_listing_article,
        fetch_user_content,
        ask_about_content,
        save_note,
        index_content,
        recall,
    ]


def pytest_configure(config):
    """Print eval model config when running eval tests."""
    # Only print when eval marker is selected
    markers = config.option.markexpr
    if markers and "eval" in markers:
        model = os.getenv("EVAL_MODEL", "(not set)")
        base_url = os.getenv("EVAL_BASE_URL", "(default)")
        api_key = os.getenv("EVAL_API_KEY", "")
        key_hint = (
            f"{api_key[:8]}...{api_key[-4:]}" if len(api_key) > 12 else "(not set)"
        )
        print("\n  Eval config:")
        print(f"    model:    {model}")
        print(f"    base_url: {base_url}")
        print(f"    api_key:  {key_hint}")
        print()
