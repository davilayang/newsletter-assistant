# tests/agent/test_inject_response_policy_for_turn.py
# Mirrors test_inject_lens_for_turn.py. The two paths run in parallel —
# policy_log records the new selector's output for comparison against
# lens_log while the migration matures (see plan §"Roadmap 5 — Lens
# demotion").

import sqlite3

from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_inject_response_policy_for_turn_writes_policy_log(
    tmp_path, monkeypatch
) -> None:
    """A successful inject_response_policy_for_turn writes a `policy_log`
    row with the classifier's intent and selected policy."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)
    sstore.create_session("s1", db_path=sdb)
    raw_store.apply_topic_diff(
        "c1",
        {
            "title": "Article X",
            "core_mechanism": "the X mechanism",
            "transferable_pattern": "apply X",
        },
        generator_version="v4",
        db_path=rdb,
    )
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    # Stub the intent classifier so we don't hit a real LLM
    async def _stub(text: str) -> str:
        return "applicability"

    monkeypatch.setattr("agent.memory.intent_classifier._default_llm_classify", _stub)

    # Track the active content_id so the policy can hook on it
    from agent.tools._common import set_active_content_id

    set_active_content_id("s1", "c1")

    agent = NewsletterAssistant(session_id="s1")
    chat_ctx = ChatContext()
    await agent.inject_response_policy_for_turn(
        chat_ctx, "how does this apply to my work?"
    )

    conn = sqlite3.connect(sdb)
    try:
        rows = conn.execute(
            "SELECT intent, opening_angle, hook_anchor, next_move_type, "
            "topic_content_id, topic_prompt_label FROM policy_log "
            "WHERE session_id = 's1'"
        ).fetchall()
    finally:
        conn.close()
    # topic_prompt_label snapshots the extraction prompt that produced the
    # injected card — here "v4" from the apply_topic_diff fixture above.
    assert rows == [("applicability", "apply", "apply X", "guided_reading", "c1", "v4")]
    # System message was appended with the policy note
    assert len(chat_ctx.items) >= 1


@pytest.mark.asyncio
async def test_inject_response_policy_for_turn_still_writes_lens_log(
    tmp_path, monkeypatch
) -> None:
    """During the parallel-running phase, calling the policy path does NOT
    break the lens path. The Agent runs both via inject_lens_for_turn first."""
    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    db = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)
    sstore.create_session("s1", db_path=db)

    async def _stub(text: str) -> str:
        return "mechanism"

    monkeypatch.setattr("agent.memory.intent_classifier._default_llm_classify", _stub)

    agent = NewsletterAssistant(session_id="s1")
    chat_ctx = ChatContext()
    await agent.inject_lens_for_turn(chat_ctx, "how does this work?")
    await agent.inject_response_policy_for_turn(chat_ctx, "how does this work?")

    conn = sqlite3.connect(db)
    try:
        lens_rows = conn.execute("SELECT COUNT(*) FROM lens_log").fetchone()[0]
        policy_rows = conn.execute("SELECT COUNT(*) FROM policy_log").fetchone()[0]
    finally:
        conn.close()
    assert lens_rows == 1
    assert policy_rows == 1


@pytest.mark.asyncio
async def test_inject_response_policy_for_turn_system_message_contains_policy_note(
    tmp_path, monkeypatch
) -> None:
    """The injected system message contains the opening_angle and next_move
    (the agent reads these to shape its reply)."""
    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    db = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)
    sstore.create_session("s1", db_path=db)

    async def _stub(text: str) -> str:
        return "mechanism"

    monkeypatch.setattr("agent.memory.intent_classifier._default_llm_classify", _stub)

    agent = NewsletterAssistant(session_id="s1")
    chat_ctx = ChatContext()
    await agent.inject_response_policy_for_turn(chat_ctx, "how does it work?")

    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    full = "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)
    assert "explain" in full
    assert "paraphrase_check" in full


@pytest.mark.asyncio
async def test_inject_response_policy_for_turn_no_session_id_is_noop(
    tmp_path,
) -> None:
    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    agent = NewsletterAssistant(session_id=None)
    chat_ctx = ChatContext()
    await agent.inject_response_policy_for_turn(chat_ctx, "anything")
    assert len(chat_ctx.items) == 0


@pytest.mark.asyncio
async def test_lens_and_policy_log_share_turn_index(tmp_path, monkeypatch) -> None:
    """Regression for the off-by-one bug: when both inject methods are
    called with the same explicit `turn_index=N`, `lens_log.turn_index`
    and `policy_log.turn_index` MUST both record N. This is the
    load-bearing invariant for the Roadmap 5 dual-log join."""
    import asyncio

    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from livekit.agents import ChatContext

    with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
        from agent.agent import NewsletterAssistant

    db = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)
    sstore.create_session("s1", db_path=db)

    async def _stub(text: str) -> str:
        return "mechanism"

    monkeypatch.setattr("agent.memory.intent_classifier._default_llm_classify", _stub)

    agent = NewsletterAssistant(session_id="s1")
    chat_ctx = ChatContext()
    # Drive the same gather pattern the production callers use.
    await asyncio.gather(
        agent.inject_lens_for_turn(chat_ctx, "hello", turn_index=7),
        agent.inject_response_policy_for_turn(chat_ctx, "hello", turn_index=7),
    )

    conn = sqlite3.connect(db)
    try:
        lens_idx = conn.execute(
            "SELECT turn_index FROM lens_log WHERE session_id='s1'"
        ).fetchone()[0]
        policy_idx = conn.execute(
            "SELECT turn_index FROM policy_log WHERE session_id='s1'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert lens_idx == 7
    assert policy_idx == 7
    # And `_turn_index` did NOT auto-advance — the caller owns the counter
    # under explicit-turn_index mode (asyncio.gather requires this so both
    # methods read a stable value).
    assert agent._turn_index == 0


@pytest.mark.asyncio
async def test_default_llm_classify_routes_through_classifier_chain(
    monkeypatch,
) -> None:
    """Real-path test: `_default_llm_classify` is the production code
    that goes through `core.llm.call_structured`. Phase 3 tests inject
    a fake `llm_fn` and bypass this — same gap that hid Phase 1's
    fence-decode and Phase 2's dormant-v4. Verify the wiring routes
    through the dedicated `build_intent_classifier_chain` (not the
    default sub-agent chain) and returns the parsed intent label."""
    from agent.memory.intent_classifier import IntentLabel
    from core.llm import LLMCallResult

    captured: dict[str, object] = {}

    async def _fake_call_structured(**kwargs):
        captured.update(kwargs)
        label = IntentLabel(intent="applicability")
        metrics = LLMCallResult(
            text='{"intent": "applicability"}',
            model="stub/model",
            input_tokens=10,
            output_tokens=2,
            duration_ms=42.0,
        )
        return label, metrics

    monkeypatch.setattr("core.llm.call_structured", _fake_call_structured)

    from agent.memory.intent_classifier import _default_llm_classify
    from core.llm import build_intent_classifier_chain

    out = await _default_llm_classify("how do I apply this to my work?")
    assert out == "applicability"
    assert captured["caller_name"] == "intent_classifier"
    assert captured["chain_builder"] is build_intent_classifier_chain
    assert captured["schema"] is IntentLabel
