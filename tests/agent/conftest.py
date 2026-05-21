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
# Mirror the agent's resolution: prompts/main_agent/<label>.md, stripping
# the design-notes header above the first `\n---\n` so the fixture matches
# what the LLM actually sees.
from core.config import settings as _settings

_PROMPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "agent"
    / "src"
    / "agent"
    / "prompts"
    / "main_agent"
    / f"{_settings.main_agent_prompt_label}.md"
)
_PROMPT_RAW = _PROMPT_PATH.read_text()
_SEPARATOR = "\n---\n"
_PROMPT_TEXT = (
    _PROMPT_RAW.split(_SEPARATOR, 1)[1].lstrip()
    if _SEPARATOR in _PROMPT_RAW
    else _PROMPT_RAW
)


@pytest.fixture(autouse=True)
def _default_memory_lens_enabled(monkeypatch):
    """Default `MEMORY_LENS_ENABLED=true` for every agent test.

    `services/agent/src/agent/memory/lenses._lens_enabled` reads the flag
    via `os.getenv` per call; a developer `.env` with the flag flipped
    off would otherwise leak into tests that don't isolate it explicitly.
    Tests that need to exercise the flag-off path call
    `monkeypatch.setenv("MEMORY_LENS_ENABLED", "false")` themselves — that
    `setenv` is layered on top of this one and undone first at teardown,
    so the override is observed during the test body.
    """
    monkeypatch.setenv("MEMORY_LENS_ENABLED", "true")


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
