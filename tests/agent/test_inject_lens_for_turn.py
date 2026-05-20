# tests/agent/test_inject_lens_for_turn.py
# Verifies the shared lens-injection method used by both voice (STT) and text
# (chat box) turn-entry paths. The text path was previously bypassing this
# entirely — generate_reply skips on_user_turn_completed.

import sqlite3

from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_inject_lens_for_turn_writes_lens_log(tmp_path, monkeypatch) -> None:
    """inject_lens_for_turn appends to chat_ctx, advances turn counter, logs."""
    import knowledge.session_store as store
    import knowledge.user_store as ustore

    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    db = tmp_path / "test_inject.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)
    store.create_session("text-session", db_path=db)

    agent = NewsletterAssistant(session_id="text-session")
    assert agent._turn_index == 0

    chat_ctx = ChatContext()
    await agent.inject_lens_for_turn(chat_ctx, "summarise this article")

    assert agent._turn_index == 1
    assert len(chat_ctx.items) >= 1  # lens system message appended

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT lens, turn_index FROM lens_log WHERE session_id = 'text-session'"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0][1] == 0  # the original turn_index was logged, before increment


@pytest.mark.asyncio
async def test_inject_lens_for_turn_advances_counter_on_failure(
    tmp_path, monkeypatch
) -> None:
    """If inject_per_turn raises, turn_index still advances (monotonic invariant)."""
    import knowledge.session_store as store
    import knowledge.user_store as ustore

    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    db = tmp_path / "test_inject_fail.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)
    store.create_session("fail-session", db_path=db)

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated lens failure")

    monkeypatch.setattr("agent.agent.inject_per_turn", _boom)

    agent = NewsletterAssistant(session_id="fail-session")
    chat_ctx = ChatContext()

    # Must not raise — fail-soft.
    await agent.inject_lens_for_turn(chat_ctx, "anything")

    assert agent._turn_index == 1


@pytest.mark.asyncio
async def test_inject_lens_for_turn_no_session_id_is_noop(tmp_path) -> None:
    """Safety guard: agent constructed without session_id should not call into store."""
    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    agent = NewsletterAssistant(session_id=None)
    chat_ctx = ChatContext()

    await agent.inject_lens_for_turn(chat_ctx, "anything")

    assert agent._turn_index == 0  # not advanced — early return
    assert len(chat_ctx.items) == 0  # nothing appended
