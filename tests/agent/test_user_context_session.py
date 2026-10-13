"""Session start wires the user-context sync and the per-session tool.

`start_user_context()` is what `session()` calls beside the profile-regen
check: it starts the Notion sync in a worker thread without waiting for it,
and returns a `get_user_context` tool built for this session. That tool waits
for its session's sync, at most 1.5 s, before reading the store, so a first
question asked during the greeting still gets the fresh edition when the sync
is quick, and the last edition when it is not.
"""

import asyncio
import threading
import time

from pathlib import Path
from unittest.mock import MagicMock

import pytest

KOS = "page-kos"
OLD_BODY = "Recall has five lanes."
NEW_BODY = "Recall has six lanes."


@pytest.fixture
def db(tmp_path, monkeypatch) -> Path:
    from core.config import Settings, settings
    from knowledge import user_store

    # Fail on a missing field before touching `settings`: a failed setattr on
    # a pydantic Settings prints its repr, which carries live API keys.
    for field in ("notion_lookup_token", "notion_context_data_source_id"):
        assert field in Settings.model_fields
    path = tmp_path / "user_model.db"
    monkeypatch.setattr(user_store, "DB_PATH", path)
    monkeypatch.setattr(settings, "notion_lookup_token", "secret_test")
    monkeypatch.setattr(settings, "notion_context_data_source_id", "ctx-ds")
    _write(path, OLD_BODY, "2026-10-01T09:00:00.000Z")
    return path


def _write(db: Path, body: str, edited: str, *, name="Knowledge OS") -> None:
    from knowledge.user_store import upsert_context_page

    upsert_context_page(
        KOS,
        name=name,
        aliases="kos",
        body_md=body,
        truncated=False,
        notion_edited_at=edited,
        db_path=db,
    )


def _ctx():
    ctx = MagicMock()
    ctx.session = MagicMock()
    return ctx


_RUNNING: list[tuple[threading.Event, threading.Event]] = []


@pytest.fixture(autouse=True)
def _join_workers():
    """Release every fake sync a test started and wait for it to finish, so
    no worker thread outlives its test."""
    yield
    for release, finished in _RUNNING:
        release.set()
        finished.wait(timeout=5)
    _RUNNING.clear()


def _slow_sync(
    db: Path, release: threading.Event, started: threading.Event, *, name="Knowledge OS"
):
    finished = threading.Event()
    _RUNNING.append((release, finished))

    def sync(**_kwargs) -> None:
        try:
            started.set()
            release.wait(timeout=10)
            _write(db, NEW_BODY, "2026-10-02T09:00:00.000Z", name=name)
        finally:
            finished.set()

    sync.finished = finished  # type: ignore[attr-defined]
    return sync


async def test_start_returns_the_tool_without_waiting_for_the_sync(
    db, monkeypatch
) -> None:
    from agent.tools import user_context

    release, started = threading.Event(), threading.Event()
    monkeypatch.setattr(
        user_context, "sync_user_context", _slow_sync(db, release, started)
    )

    t0 = time.monotonic()
    tool = user_context.start_user_context()
    elapsed = time.monotonic() - t0

    try:
        assert elapsed < 0.5
        assert tool.info.name == "get_user_context"
        # The name list is built from the store as it was before this sync.
        assert "Knowledge OS (kos)" in tool.info.description
        await asyncio.to_thread(started.wait, 5)
        assert started.is_set()
    finally:
        release.set()


async def test_the_description_is_the_store_before_this_sessions_sync(
    db, monkeypatch
) -> None:
    from agent.tools import user_context

    release, started = threading.Event(), threading.Event()
    sync = _slow_sync(db, release, started, name="Renamed OS")
    monkeypatch.setattr(user_context, "sync_user_context", sync)

    tool = user_context.start_user_context()
    release.set()
    await asyncio.to_thread(sync.finished.wait, 5)

    assert "Knowledge OS (kos)" in tool.info.description
    assert "Renamed OS" not in tool.info.description


async def test_a_call_during_a_quick_sync_waits_and_gets_the_new_edition(
    db, monkeypatch
) -> None:
    from agent.tools import user_context

    release, started = threading.Event(), threading.Event()
    monkeypatch.setattr(
        user_context, "sync_user_context", _slow_sync(db, release, started)
    )
    tool = user_context.start_user_context()

    threading.Timer(0.3, release.set).start()
    out = await tool._func(_ctx(), query="kos")

    assert NEW_BODY in out


async def test_a_call_during_a_hung_sync_returns_the_last_edition_after_the_cap(
    db, monkeypatch
) -> None:
    from agent.tools import user_context

    release, started = threading.Event(), threading.Event()
    monkeypatch.setattr(
        user_context, "sync_user_context", _slow_sync(db, release, started)
    )
    tool = user_context.start_user_context()

    try:
        t0 = time.monotonic()
        out = await tool._func(_ctx(), query="kos")
        elapsed = time.monotonic() - t0
    finally:
        release.set()

    assert OLD_BODY in out
    assert 1.3 <= elapsed <= 1.7


async def test_the_wait_does_not_block_the_event_loop(db, monkeypatch) -> None:
    from agent.tools import user_context

    release, started = threading.Event(), threading.Event()
    monkeypatch.setattr(
        user_context, "sync_user_context", _slow_sync(db, release, started)
    )
    tool = user_context.start_user_context()
    ticks = 0

    async def heartbeat() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    beat = asyncio.create_task(heartbeat())
    try:
        await tool._func(_ctx(), query="kos")
    finally:
        beat.cancel()
        release.set()

    assert ticks >= 20  # about 30 in 1.5 s when the loop stays free


async def test_a_call_after_a_timed_out_wait_gets_the_sync_once_it_lands(
    db, monkeypatch
) -> None:
    from agent.tools import user_context

    release, started = threading.Event(), threading.Event()
    sync = _slow_sync(db, release, started)
    monkeypatch.setattr(user_context, "sync_user_context", sync)
    tool = user_context.start_user_context()

    assert OLD_BODY in await tool._func(_ctx(), query="kos")  # waited 1.5 s, gave up
    release.set()
    await asyncio.to_thread(sync.finished.wait, 5)

    assert NEW_BODY in await tool._func(_ctx(), query="kos")


async def test_a_call_after_the_sync_finished_does_not_wait(db, monkeypatch) -> None:
    from agent.tools import user_context

    monkeypatch.setattr(
        user_context,
        "sync_user_context",
        lambda **_: _write(db, NEW_BODY, "2026-10-02T09:00:00.000Z"),
    )
    tool = user_context.start_user_context()
    await asyncio.sleep(0.2)

    t0 = time.monotonic()
    out = await tool._func(_ctx(), query="kos")

    assert time.monotonic() - t0 < 0.5
    assert NEW_BODY in out


async def test_a_failed_sync_does_not_break_the_tool(db, monkeypatch) -> None:
    from agent.tools import user_context

    def boom(**_kwargs) -> None:
        raise RuntimeError("sync blew up")

    monkeypatch.setattr(user_context, "sync_user_context", boom)
    tool = user_context.start_user_context()

    out = await tool._func(_ctx(), query="kos")

    assert OLD_BODY in out


async def test_not_configured_starts_no_sync_and_offers_no_tool(
    db, monkeypatch
) -> None:
    from agent.tools import user_context
    from core.config import settings

    calls: list = []
    monkeypatch.setattr(user_context, "sync_user_context", lambda **k: calls.append(k))
    monkeypatch.setattr(settings, "notion_context_data_source_id", "")

    tool = user_context.start_user_context()
    await asyncio.sleep(0.1)

    assert calls == []
    assert tool is None


def test_the_agent_takes_the_session_tool_list() -> None:
    from agent.agent import _ALL_TOOLS, NewsletterAssistant
    from agent.tools import user_context

    session_tool = user_context.build_get_user_context_tool()
    tools = [t for t in _ALL_TOOLS if t is not user_context.get_user_context]
    tools.append(session_tool)

    agent = NewsletterAssistant(tools=tools)

    names = [t.info.name for t in agent.tools]
    assert names.count("get_user_context") == 1
    assert session_tool in agent.tools
    assert user_context.get_user_context not in agent.tools


def test_the_eval_harness_describes_the_tool_from_invented_pages(all_tools) -> None:
    [tool] = [t for t in all_tools if t.info.name == "get_user_context"]
    description = tool.info.description
    assert "Knowledge OS (kos, knowledge os)" in description
    assert "Pricing pipeline" in description


def test_the_static_tool_is_the_one_registered_for_production() -> None:
    from agent.agent import _ALL_TOOLS
    from agent.tools import user_context

    assert user_context.get_user_context in _ALL_TOOLS
    assert user_context.get_user_context.info.name == "get_user_context"
    assert user_context.build_get_user_context_tool().info.name == "get_user_context"


def test_by_default_the_agent_takes_every_production_tool() -> None:
    from agent.agent import _ALL_TOOLS, NewsletterAssistant

    agent = NewsletterAssistant()

    assert {t.info.name for t in agent.tools} == {t.info.name for t in _ALL_TOOLS}


def test_the_session_tool_list_swaps_in_the_session_tool() -> None:
    from agent.agent import _ALL_TOOLS, _session_tools
    from agent.tools import user_context

    session_tool = user_context.build_get_user_context_tool()

    tools = _session_tools(session_tool)

    assert session_tool in tools
    assert user_context.get_user_context not in tools
    assert len(tools) == len(_ALL_TOOLS)


def test_without_a_session_tool_the_session_offers_no_user_context() -> None:
    from agent.agent import _ALL_TOOLS, _session_tools

    tools = _session_tools(None)

    assert "get_user_context" not in {t.info.name for t in tools}
    assert len(tools) == len(_ALL_TOOLS) - 1
