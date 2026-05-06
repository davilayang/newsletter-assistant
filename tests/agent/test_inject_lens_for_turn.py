# tests/agent/test_inject_lens_for_turn.py
# Verifies the shared lens-injection method used by both voice (STT) and text
# (chat box) turn-entry paths. The text path was previously bypassing this
# entirely — generate_reply skips on_user_turn_completed.

import sqlite3

import pytest


@pytest.mark.asyncio
async def test_l1_path_logs_without_appending_to_chat_ctx(
    tmp_path, monkeypatch
) -> None:
    """Default (READ_LAYER=l1): no per-turn message appended; lens_log row written."""
    import knowledge.session_store as store

    from agent.agent import NewsletterAssistant
    from livekit.agents import ChatContext

    monkeypatch.delenv("READ_LAYER", raising=False)  # default → "l1"
    db = tmp_path / "test_inject_l1.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    store.create_session("l1-session", db_path=db)

    agent = NewsletterAssistant(session_id="l1-session")
    assert agent._turn_index == 0

    chat_ctx = ChatContext()
    await agent.inject_lens_for_turn(chat_ctx, "summarise this article")

    assert agent._turn_index == 1
    # L1 path does NOT append to chat_ctx — the strip lives in the system prompt.
    assert len(chat_ctx.items) == 0

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT lens, chosen_by, path, l1_present, turn_index "
            "FROM lens_log WHERE session_id = 'l1-session'"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0][0] == "l1_only"
    assert rows[0][1] == "n/a"
    assert rows[0][2] == "l1_only"
    assert rows[0][3] == 1
    assert rows[0][4] == 0  # original turn_index, before increment


@pytest.mark.asyncio
async def test_legacy_lens_path_appends_and_logs(tmp_path, monkeypatch) -> None:
    """READ_LAYER=lens (rollback): legacy path keeps appending + logging."""
    import knowledge.session_store as store

    from agent.agent import NewsletterAssistant
    from livekit.agents import ChatContext

    monkeypatch.setenv("READ_LAYER", "lens")
    db = tmp_path / "test_inject_lens.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    store.create_session("legacy-session", db_path=db)

    agent = NewsletterAssistant(session_id="legacy-session")
    chat_ctx = ChatContext()
    await agent.inject_lens_for_turn(chat_ctx, "summarise this article")

    assert agent._turn_index == 1
    assert len(chat_ctx.items) >= 1  # legacy lens system message

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT lens, turn_index FROM lens_log "
            "WHERE session_id = 'legacy-session'"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0][1] == 0


@pytest.mark.asyncio
async def test_l1_path_advances_counter_on_failure(tmp_path, monkeypatch) -> None:
    """If lens_log write raises, turn_index still advances (monotonic invariant)."""
    import knowledge.session_store as store

    from agent.agent import NewsletterAssistant
    from livekit.agents import ChatContext

    monkeypatch.delenv("READ_LAYER", raising=False)
    db = tmp_path / "test_inject_l1_fail.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    store.create_session("l1-fail-session", db_path=db)

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated store failure")

    monkeypatch.setattr("agent.agent.session_store.append_lens_log", _boom)

    agent = NewsletterAssistant(session_id="l1-fail-session")
    chat_ctx = ChatContext()
    await agent.inject_lens_for_turn(chat_ctx, "anything")

    assert agent._turn_index == 1


@pytest.mark.asyncio
async def test_legacy_path_advances_counter_on_failure(tmp_path, monkeypatch) -> None:
    """READ_LAYER=lens: if inject_per_turn raises, turn_index still advances."""
    import knowledge.session_store as store

    from agent.agent import NewsletterAssistant
    from livekit.agents import ChatContext

    monkeypatch.setenv("READ_LAYER", "lens")
    db = tmp_path / "test_inject_lens_fail.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    store.create_session("legacy-fail-session", db_path=db)

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated lens failure")

    monkeypatch.setattr("agent.agent.inject_per_turn", _boom)

    agent = NewsletterAssistant(session_id="legacy-fail-session")
    chat_ctx = ChatContext()
    await agent.inject_lens_for_turn(chat_ctx, "anything")

    assert agent._turn_index == 1


@pytest.mark.asyncio
async def test_inject_lens_for_turn_no_session_id_is_noop(tmp_path) -> None:
    """Safety guard: agent constructed without session_id should not call into store."""
    from agent.agent import NewsletterAssistant
    from livekit.agents import ChatContext

    agent = NewsletterAssistant(session_id=None)
    chat_ctx = ChatContext()

    await agent.inject_lens_for_turn(chat_ctx, "anything")

    assert agent._turn_index == 0  # not advanced — early return
    assert len(chat_ctx.items) == 0  # nothing appended
