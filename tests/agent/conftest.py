# tests/agent/conftest.py
"""Shared fixtures for agent evaluation tests."""

import os

from pathlib import Path

import pytest

from agent.tools import (
    ask_about_content,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
    index_content,
    recall,
    save_note,
)

# --- Load system prompt (plain text — no Jinja templating) ---
_PROMPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "agent"
    / "src"
    / "agent"
    / "prompts"
    / "main_agent.md"
)
_PROMPT_TEXT = _PROMPT_PATH.read_text()


@pytest.fixture
def system_prompt() -> str:
    """System prompt as it ships in production."""
    return _PROMPT_TEXT


@pytest.fixture
def all_tools() -> list:
    """All agent tools (no Gmail mock needed — `agent.tools` doesn't call
    Gmail at import time; only at runtime inside the subscription fetchers).
    """
    return [
        fetch_subscription,
        fetch_subscription,
        fetch_subscription_item,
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
