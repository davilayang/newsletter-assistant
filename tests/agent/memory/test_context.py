# tests/agent/memory/test_context.py


def test_build_chat_context_default_emits_assistant_role(tmp_path, monkeypatch) -> None:
    """system_as_user=False (default): session-prefix lands as assistant role."""
    import knowledge.session_store as sstore

    from agent.memory.context import build_chat_context

    sdb = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    sstore.create_session("seed", db_path=sdb)  # forces DDL init

    chat_ctx = build_chat_context()
    roles = [getattr(m, "role", None) for m in chat_ctx.items]
    # First session: only the timestamp message lands; role must be assistant.
    assert roles == ["assistant"]


def test_build_chat_context_system_as_user_flips_assistant_to_user(
    tmp_path,
    monkeypatch,
) -> None:
    """system_as_user=True (Ollama Qwen fallback): assistant-role prefix
    messages must land as `user` role so Qwen's chat template doesn't drop
    them."""
    import knowledge.session_store as sstore

    from agent.memory.context import build_chat_context

    sdb = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    sstore.create_session("seed", db_path=sdb)

    chat_ctx = build_chat_context(system_as_user=True)
    roles = [getattr(m, "role", None) for m in chat_ctx.items]
    assert roles == ["user"]


def test_build_chat_context_no_longer_injects_prior_summaries(
    tmp_path, monkeypatch
) -> None:
    """Phase 0 of the session-memory redesign: prior-session summaries are no
    longer injected at session start (the recap prime was near-useless as a
    next-session signal). Generation/storage stay intact — only the injection
    is removed — so the prefix degrades to timestamp-only even when prior
    sessions carry summaries."""
    import knowledge.session_store as sstore

    from agent.memory.context import build_chat_context

    sdb = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)

    sstore.create_session("prior", db_path=sdb)
    sstore.end_session(
        "prior",
        summary="User compared dbt incremental models to snapshot strategies.",
        db_path=sdb,
    )

    chat_ctx = build_chat_context()

    full = _ctx_text(chat_ctx)
    assert "Previous conversation session summaries" not in full
    assert "dbt incremental models" not in full
    roles = [getattr(m, "role", None) for m in chat_ctx.items]
    assert roles == ["assistant"]  # timestamp-only


def _ctx_text(chat_ctx) -> str:
    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    return "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)
