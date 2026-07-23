# tests/agent/memory/test_context.py


def test_inject_per_turn_injects_canonical_profile_card(tmp_path, monkeypatch) -> None:
    """When profile_attrs has currently-valid rows, the system message
    contains the canonical card."""
    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from core.config import settings
    from livekit.agents import ChatContext

    db = tmp_path / "test_card.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)
    monkeypatch.setattr(settings, "inject_profile_card", True)

    sstore.create_session("s1", db_path=db)

    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.add_fact("role", "I am a data scientist", db_path=db)
    ustore.apply_profile_diff(
        {"role": "data scientist focused on dbt"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )

    chat_ctx = ChatContext()
    inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    full = _ctx_text(chat_ctx)
    assert "data scientist focused on dbt" in full
    assert "User profile" in full


def test_inject_per_turn_omits_profile_when_card_empty(tmp_path, monkeypatch) -> None:
    """No currently-valid profile_attrs rows → no Profile Card block (raw
    facts are no longer injected as of v0.31.0)."""
    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    db = tmp_path / "test_fallthrough.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)

    sstore.create_session("s1", db_path=db)

    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.add_fact("role", "data engineer", db_path=db)

    chat_ctx = ChatContext()
    result = inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    full = _ctx_text(chat_ctx)
    assert "User profile" not in full
    assert "data engineer" not in full
    assert result.profile_source == "none"
    assert result.profile_attrs_count == 0


def test_inject_per_turn_skips_profile_when_flag_off(tmp_path, monkeypatch) -> None:
    """Default-off inject_profile_card: with populated profile_attrs, the
    Profile Card block is suppressed and the InjectResult reports no profile.

    Same authority-inversion reasoning as the sibling Topic Card drop — a
    system-role profile block out-ranks the tool-role source. Gated default-off;
    flip INJECT_PROFILE_CARD=true to restore the historical always-on injection
    (the A/B baseline for the personalization-revamp ablation eval)."""
    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    db = tmp_path / "test_profile_flag_off.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)

    sstore.create_session("s1", db_path=db)

    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "data scientist focused on dbt"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=db,
    )

    chat_ctx = ChatContext()
    result = inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    full = _ctx_text(chat_ctx)
    assert "User profile" not in full
    assert "data scientist focused on dbt" not in full
    assert result.profile_source == "none"
    assert result.profile_attrs_count == 0


def test_inject_per_turn_includes_topic_card_when_present(
    tmp_path, monkeypatch
) -> None:
    """When inject_topic_card is on and a content_id with a Topic Card is
    active, inject_per_turn inserts a 'Topic card:' block BEFORE the
    Profile Card block. Flag-ON path only — flag defaults off in prod
    (0.46.7 card-ablation eval)."""
    import knowledge.session_store as sstore
    import knowledge.store as corpus
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from core.config import settings
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(corpus, "DB_PATH", rdb)
    monkeypatch.setattr(settings, "inject_topic_card", True)
    monkeypatch.setattr(settings, "inject_profile_card", True)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "data scientist focused on dbt"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=sdb,
    )
    corpus.apply_topic_diff(
        "c1",
        {
            "title": "Article about X",
            "core_mechanism": "The X mechanism",
            "transferable_pattern": "Apply X",
        },
        generator_version="v4",
        db_path=rdb,
    )

    chat_ctx = ChatContext()
    inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
        content_id="c1",
    )

    full = _ctx_text(chat_ctx)
    assert "Topic card" in full
    assert "Article about X" in full
    assert "The X mechanism" in full
    assert full.index("Topic card") < full.index("User profile")


def test_inject_per_turn_skips_topic_card_when_flag_off(tmp_path, monkeypatch) -> None:
    """Default-off flag: with a populated Topic Card AND Profile Card, the
    Topic Card block is suppressed while the Profile Card still injects.

    Card-ablation eval finding: the per-turn Topic Card, injected as a
    system message, structurally out-ranks the tool-role source and
    suppresses verified ask_about_content retrieval. Gated default-off."""
    import knowledge.session_store as sstore
    import knowledge.store as corpus
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from core.config import settings
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(corpus, "DB_PATH", rdb)
    monkeypatch.setattr(settings, "inject_topic_card", False)
    monkeypatch.setattr(settings, "inject_profile_card", True)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "data scientist focused on dbt"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=sdb,
    )
    corpus.apply_topic_diff(
        "c1",
        {
            "title": "Article about X",
            "core_mechanism": "The X mechanism",
            "transferable_pattern": "Apply X",
        },
        generator_version="v4",
        db_path=rdb,
    )

    chat_ctx = ChatContext()
    result = inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
        content_id="c1",
    )

    full = _ctx_text(chat_ctx)
    assert "User profile" in full
    assert "Topic card" not in full
    assert result.topic_attrs_count == 0
    assert result.topic_content_id is None
    assert result.topic_card_message == ""


def test_inject_per_turn_omits_topic_card_when_absent(tmp_path, monkeypatch) -> None:
    """No content_id, or content_id with no rows → no Topic Card block."""
    import knowledge.session_store as sstore
    import knowledge.store as corpus
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(corpus, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    chat_ctx = ChatContext()
    inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    full = _ctx_text(chat_ctx)
    assert "Topic card" not in full


def test_inject_per_turn_result_surfaces_topic_and_profile_counts(
    tmp_path, monkeypatch
) -> None:
    """The InjectResult carries the counts the caller needs to mirror into
    Langfuse via buffer_topic_card / buffer_profile_card. Flag-ON path —
    flag defaults off in prod (0.46.7 card-ablation eval)."""
    import knowledge.session_store as sstore
    import knowledge.store as corpus
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from core.config import settings
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(corpus, "DB_PATH", rdb)
    monkeypatch.setattr(settings, "inject_topic_card", True)
    monkeypatch.setattr(settings, "inject_profile_card", True)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "scientist", "project": "newsletter-os"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=sdb,
    )
    corpus.apply_topic_diff(
        "c1",
        {
            "title": "T",
            "core_mechanism": "M",
            "transferable_pattern": "P",
        },
        generator_version="v4",
        db_path=rdb,
    )

    result = inject_per_turn(
        ChatContext(),
        user_text="apply this to my work",
        session_id="s1",
        turn_index=0,
        content_id="c1",
    )

    assert result.topic_content_id == "c1"
    assert result.topic_attrs_count == 3
    assert result.profile_attrs_count == 2
    assert result.profile_source == "card"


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
