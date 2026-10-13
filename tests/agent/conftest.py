# tests/agent/conftest.py
"""Shared fixtures for agent evaluation tests."""

import os

from functools import partial

import pytest

from agent.tools import (
    ask_about_content,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
    list_subscription_sources,
    recall,
    resume_last_piece,
    save_brief,
    save_note,
    start_apply_coaching,
    user_context,
)
from core.config import settings as _settings
from core.prompts import get_prompt
from knowledge.user_store import ContextPageRow
from livekit.agents import function_tool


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


def _invented_user_context_tool():
    """Describe the tool from invented pages so probes never read the live Notion database."""

    def page(name: str, aliases: str) -> ContextPageRow:
        return ContextPageRow("id", name, aliases, "", False, "", "", "")

    pages = [page("Knowledge OS", "kos, knowledge os"), page("Pricing pipeline", "")]
    return function_tool(
        user_context.get_user_context._func,
        name="get_user_context",
        description=user_context.tool_description(pages),
    )


@pytest.fixture
def all_tools() -> list:
    """All agent tools (no Gmail mock needed — `agent.tools` doesn't call
    Gmail at import time; only at runtime inside the subscription fetchers).
    """
    return [
        # Must match production's _ALL_TOOLS — a tool absent here can never be
        # called, which reads as unused rather than unreachable. Guarded by
        # tests/agent/test_eval_harness_matches_production_tools.py.
        list_subscription_sources,
        fetch_subscription,
        fetch_subscription_item,
        fetch_user_content,
        ask_about_content,
        save_note,
        save_brief,
        recall,
        resume_last_piece,
        start_apply_coaching,
        _invented_user_context_tool(),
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
# the factory here — one place, at collection time. It asks for a reasoning
# summary, which `run_turn` prints per turn so a red probe carries its reason.
from agent.model_factory import build_llm_for  # noqa: E402
from eval._shared import run_context  # noqa: E402
from eval._shared.prod_llm import register_llm_provider  # noqa: E402

register_llm_provider(partial(build_llm_for, reasoning_summary="detailed"))


@pytest.fixture(scope="session", autouse=True)
def _eval_run_tracing():
    """Export merge-gate runs to Langfuse, one session per run.

    Wired here for the same reason `register_llm_provider` above is: the eval
    package must not import `agent`, but the test layer may import both.

    `EVAL_RUN_ID` is set by the `test-turn-decisions*` / `test-run-effects` poe
    tasks and doubles as the Langfuse session id, so one task invocation is one
    session. Without it — or without LANGFUSE_* keys — this is a silent no-op,
    which is what keeps `poe check` and a credential-less clone unaffected.

    Two process-global hazards this fixture owns. `set_tracer_provider` is
    effectively one-shot, so this must be the FIRST installation in the pytest
    process; and the provider is never shut down before the session ends, or
    later tests in the same interpreter would lose tracing silently.
    """
    from agent import tracing

    run_id = os.getenv("EVAL_RUN_ID", "").strip()
    if run_id:
        tracing.init_for_eval(
            run_id,
            os.getenv("LANGFUSE_TRACING_ENVIRONMENT", run_context.DEFAULT_ENVIRONMENT),
            trace_name_provider=run_context.current_trace_name,
        )
        run_context.register_score_sink(tracing.post_eval_score)
    yield
    if run_id:
        tracing.force_flush()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """One Langfuse trace per merge-gate probe, scored `gate_pass` 1/0.

    The root span surrounds the whole call phase, not just the `llm.chat()`
    construction: contextvars propagate across awaits, so the auto-instrumented
    LLM span nests under this one — but only if the span is still open while
    the response stream is consumed.

    Best-effort, like everything else here. `probe_trace` swallows its own
    failures, and this wrapper re-raises the test's outcome untouched.
    """
    if not (item.get_closest_marker("eval") or item.get_closest_marker("run_effects")):
        return (yield)
    with run_context.probe_trace(item.name) as probe:
        try:
            return (yield)
        except BaseException as exc:
            probe.record((type(exc), exc, exc.__traceback__))
            raise


# `optionalhook` because pytest-json-report only declares this hookspec when it
# is loaded; plain `poe check` runs without it and would abort collection.
@pytest.hookimpl(optionalhook=True)
def pytest_json_modifyreport(json_report):
    """Stamp the run's identity into `results/<run_id>.json`.

    The report and the Langfuse session share one `run_id`, so a trace found
    months later leads back to the file that says which probe failed and why.
    The block also records the commit, the branch, whether the tree was dirty,
    and the model `config/models.yaml` actually resolved — none of which the
    old `eval_<model>_<timestamp>.json` filename carried.
    """
    run_id = os.getenv("EVAL_RUN_ID", "").strip()
    if run_id:
        json_report["run"] = run_context.run_block(run_id)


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
