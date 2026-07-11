# tests/agent/conftest.py
"""Shared fixtures for agent evaluation tests."""

import importlib
import os

import pytest

# `import core.llm.call` would resolve to the re-exported `call` function
# (core.llm/__init__.py shadows the submodule name); importlib gets the module.
_core_llm_call_module = importlib.import_module("core.llm.call")

from agent.tools import (
    ask_about_content,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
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
    label behaviour for plain `poe test-llm-probe` invocations.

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
        fetch_subscription,
        fetch_subscription_item,
        fetch_user_content,
        ask_about_content,
        save_note,
        save_brief,
        recall,
        start_apply_coaching,
    ]


async def _blocked_invoke_chain(*args, **kwargs):
    raise RuntimeError(
        "Real LLM call blocked by tests/agent/conftest.py — patch core.llm.call / "
        "core.llm.call_structured (or the tool-level extract boundary) in the test."
    )


@pytest.fixture(autouse=True)
def _no_real_llm_or_real_db(request, tmp_path, monkeypatch):
    """Unit tests must never hit a real LLM or the real data/ DBs.

    `_invoke_chain` is the single chokepoint both `core.llm.call` and
    `core.llm.call_structured` route through, so blocking it covers every
    import-time alias (`llm_call` in agent tools, summarize, extraction_cache).
    DB writes are redirected to tmp via the same helper agent_session uses.
    Eval-marked tests manage their own isolation and real-LLM access.
    """
    if request.node.get_closest_marker("eval") or request.node.get_closest_marker(
        "agent_session"
    ):
        yield
        return
    from eval.agent_session.isolation import isolated_data_dir

    monkeypatch.setattr(_core_llm_call_module, "_invoke_chain", _blocked_invoke_chain)
    with isolated_data_dir(tmp_path):
        yield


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
