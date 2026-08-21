# tests/agent/conftest.py
"""Shared fixtures for agent evaluation tests."""

import os

import pytest

from agent.tools import (
    ask_about_content,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
    list_subscription_sources,
    recall,
    save_brief,
    save_note,
    start_apply_coaching,
)
from core.config import settings as _settings
from core.prompts import get_prompt


def _prompt_labels_under_test() -> list[str]:
    """Which main_agent prompt labels to run scenarios against.

    `MAIN_AGENT_PROMPT_LABELS=v5,v5_hybrid_d` runs the full scenario suite
    once per label. Falls back to `settings.main_agent_prompt_label` (the
    production-active label) when unset — matches the original single-
    label behaviour for plain `poe test-turn-decisions` invocations.

    Cross-prompt sweep mode added 2026-06-17 to address gap G9 from the
    eval-suite dust-test: prompt iteration cycle was "swap env var, rerun,
    eyeball" with zero pass/fail matrix. Now `pytest -v` prints per-(label,
    scenario) result so a hybrid candidate's regression footprint is
    visible before merge.
    """
    raw = os.getenv("MAIN_AGENT_PROMPT_LABELS", "")
    if raw.strip():
        return [label.strip() for label in raw.split(",") if label.strip()]
    return [_settings.main_agent_prompt_label]


_LABELS_UNDER_TEST = _prompt_labels_under_test()


@pytest.fixture(
    params=_LABELS_UNDER_TEST,
    ids=[f"prompt={label}" for label in _LABELS_UNDER_TEST],
)
def system_prompt(request) -> str:
    """System prompt body for the current parametrised label.

    Single-label mode (unset env var) → one value, behaves like the old
    static fixture. Multi-label mode (`MAIN_AGENT_PROMPT_LABELS=v5,v6`)
    → pytest runs every test that consumes this fixture once per label.
    """
    return get_prompt("main_agent", request.param)


@pytest.fixture
def all_tools() -> list:
    """All agent tools (no Gmail mock needed — `agent.tools` doesn't call
    Gmail at import time; only at runtime inside the subscription fetchers).
    """
    return [
        # Registered in production's _ALL_TOOLS (services/agent/src/agent/agent.py).
        # Omitting it here made every probe measure an agent with a smaller
        # toolset than production ships, and made "list_subscription_sources
        # never fires in evals" an artifact of it never being offered.
        list_subscription_sources,
        fetch_subscription,
        fetch_subscription_item,
        fetch_user_content,
        ask_about_content,
        save_note,
        save_brief,
        recall,
        start_apply_coaching,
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


# Evals drive production's own LLM objects, but the eval package must not import
# the agent package (`newsletter-agent` already depends on `newsletter-eval`, so
# that edge would be a cycle). The test layer may import both, so it registers
# the factory here — one place, at collection time.
from agent.model_factory import build_llm_for  # noqa: E402
from eval._shared.prod_llm import register_llm_provider  # noqa: E402

register_llm_provider(build_llm_for)


@pytest.fixture(autouse=True)
def _placeholder_openai_key(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Give offline unit tests a syntactically-valid OpenAI key.

    Tests that construct a real plugin object (`build_agent_tts` falling back
    to OpenAI TTS when the local Kokoro server is unreachable) fail at
    construction without one, even without issuing a request. They used to
    pass by accident: the `deepeval` pytest plugin loaded `.env` on import,
    keeping a developer's real key ambient. Dropping that dependency left the
    tests depending on a credential no task supplies (`poe test` declares no
    `envfile`).

    Set only when absent, so a real key (an eval run, a deliberate live
    check) still wins.
    """
    if request.node.get_closest_marker("eval") or request.node.get_closest_marker(
        "run_effects"
    ):
        # The merge gates reach a real model. A placeholder key turns a missing
        # credential into a wall of 401s that reads as prompt failures, and
        # `is_rate_limited` doesn't classify 401 so nothing skips — let these
        # fail fast at construction instead.
        return
    if not os.getenv("OPENAI_API_KEY"):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-placeholder-not-a-real-key")
