# tests/agent/memory/test_context.py

from datetime import datetime, timedelta, timezone


def _fact(
    fact_id: int,
    relation: str,
    obj: str,
    weight: float = 1.0,
    last_used: datetime | None = None,
):
    """Build a FactRow with sensible defaults for tests."""
    from knowledge.user_store import FactRow

    now = datetime.now(tz=timezone.utc)
    return FactRow(
        id=fact_id,
        subject="user",
        relation=relation,
        object=obj,
        weight=weight,
        source="user",
        created_at=now,
        last_used_at=last_used,
        valid_from=now,
        valid_to=None,
    )


def test_select_facts_filters_by_relation() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import select_facts_for_lens

    facts = [
        _fact(1, "role", "data engineer"),
        _fact(2, "project", "dbt redesign"),
        _fact(3, "curiosity", "LLM evals"),
        _fact(4, "expertise", "Python"),
        _fact(5, "preference", "concise summaries"),
    ]

    applicability = load_lenses()["applicability"]
    selected = select_facts_for_lens(applicability, facts)
    relations = {f.relation for f in selected}
    # applicability filter: [role, project, expertise, preference]
    assert relations == {"role", "project", "expertise", "preference"}


def test_select_facts_top_k() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import select_facts_for_lens

    # 8 facts, all matching applicability filter
    facts = [_fact(i, "expertise", f"skill_{i}") for i in range(8)]
    applicability = load_lenses()["applicability"]
    selected = select_facts_for_lens(applicability, facts, k=6)
    assert len(selected) == 6


def test_select_facts_orders_by_recency() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import select_facts_for_lens

    now = datetime.now(tz=timezone.utc)
    facts = [
        _fact(1, "role", "old", last_used=now - timedelta(days=10)),
        _fact(2, "role", "newer", last_used=now - timedelta(days=1)),
        _fact(3, "role", "never_used", last_used=None),
    ]
    applicability = load_lenses()["applicability"]
    selected = select_facts_for_lens(applicability, facts, k=10)
    # Most recently used first; never-used (NULL last_used_at) sorts last
    assert [f.object for f in selected] == ["newer", "old", "never_used"]


def test_select_facts_orders_by_weight_then_recency() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import select_facts_for_lens

    now = datetime.now(tz=timezone.utc)
    facts = [
        _fact(1, "role", "low_weight_recent", weight=0.5, last_used=now),
        _fact(
            2, "role", "high_weight_old", weight=1.0, last_used=now - timedelta(days=30)
        ),
    ]
    applicability = load_lenses()["applicability"]
    selected = select_facts_for_lens(applicability, facts, k=10)
    # Weight DESC primary, recency DESC secondary
    assert [f.object for f in selected] == ["high_weight_old", "low_weight_recent"]


def test_select_facts_empty_input() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import select_facts_for_lens

    applicability = load_lenses()["applicability"]
    assert select_facts_for_lens(applicability, []) == []


def test_select_facts_no_match() -> None:
    """If no fact matches the lens's relation_filter, returns empty."""
    from agent.memory import load_lenses
    from agent.memory.context import select_facts_for_lens

    facts = [_fact(1, "role", "data engineer")]
    explore = load_lenses()["explore"]  # filter: [curiosity]
    assert select_facts_for_lens(explore, facts) == []


def test_compose_lens_message_with_facts() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import compose_lens_message

    facts = [_fact(1, "project", "dbt redesign")]
    applicability = load_lenses()["applicability"]
    msg = compose_lens_message(applicability, facts)
    assert "dbt redesign" in msg
    assert "applicability" not in msg.lower()  # never reveal lens machinery
    assert "user's role" in msg.lower() or "Apply the user's role" in msg


def test_compose_lens_message_suppresses_profile() -> None:
    from agent.memory import load_lenses
    from agent.memory.context import compose_lens_message

    facts = [_fact(1, "curiosity", "LLM evals")]
    explore = load_lenses()["explore"]
    msg = compose_lens_message(explore, facts)
    # explore.suppresses_profile = True → no facts in the composed message
    assert "LLM evals" not in msg
    assert "new territory" in msg.lower() or "unfamiliar" in msg.lower()


def test_compose_lens_message_empty_facts() -> None:
    """No facts + non-suppressing lens still emits the instruction."""
    from agent.memory import load_lenses
    from agent.memory.context import compose_lens_message

    applicability = load_lenses()["applicability"]
    msg = compose_lens_message(applicability, [])
    assert "Apply the user" in msg or "user's role" in msg.lower()
    # No "Relevant about you:" prefix without facts
    assert "Relevant about you:" not in msg


def test_inject_per_turn_prefers_profile_card_over_facts(tmp_path, monkeypatch) -> None:
    """When profile_attrs has currently-valid rows, the system message
    contains the canonical card (not raw facts via the lens's
    'Relevant about you:' block)."""
    import knowledge.session_store as sstore
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    db = tmp_path / "test_card.db"
    monkeypatch.setattr(sstore, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)

    sstore.create_session("s1", db_path=db)

    # Stub out the background scheduler so add_fact doesn't churn the LLM
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    # Add a raw fact AND a canonical profile attribute that differs from it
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

    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    full = "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)
    # Canonical card surfaces
    assert "data scientist focused on dbt" in full
    assert "User profile" in full
    # Raw-fact phrasing must NOT appear
    assert "I am a data scientist" not in full


def test_inject_per_turn_falls_through_to_facts_when_card_empty(
    tmp_path, monkeypatch
) -> None:
    """No currently-valid profile_attrs rows → current behaviour
    preserved (raw facts via the lens's 'Relevant about you:' block)."""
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

    # Raw fact only, no profile_attrs row
    ustore.add_fact("role", "data engineer", db_path=db)

    chat_ctx = ChatContext()
    inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    full = "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)
    # Raw fact reaches the lens message
    assert "data engineer" in full
    # No card header present
    assert "User profile" not in full


def test_inject_per_turn_includes_topic_card_when_present(
    tmp_path, monkeypatch
) -> None:
    """When a content_id with a Topic Card is active, inject_per_turn
    inserts a 'Topic card:' block BEFORE the Profile Card block."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "data scientist focused on dbt"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=sdb,
    )
    raw_store.apply_topic_diff(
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

    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    full = "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)
    assert "Topic card" in full
    assert "Article about X" in full
    assert "The X mechanism" in full
    # Topic Card appears BEFORE Profile Card
    assert full.index("Topic card") < full.index("User profile")


def test_inject_per_turn_omits_topic_card_when_absent(tmp_path, monkeypatch) -> None:
    """No content_id, or content_id with no rows → no Topic Card block;
    existing behaviour preserved."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    chat_ctx = ChatContext()
    inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
        # content_id not supplied — no topic card
    )

    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    full = "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)
    assert "Topic card" not in full


def test_inject_per_turn_result_surfaces_topic_and_profile_counts(
    tmp_path, monkeypatch
) -> None:
    """The InjectResult carries the counts the caller needs to mirror into
    Langfuse via buffer_topic_card / buffer_profile_card."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "scientist", "project": "newsletter-os"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=sdb,
    )
    raw_store.apply_topic_diff(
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


def test_inject_per_turn_result_marks_raw_facts_fallback(tmp_path, monkeypatch) -> None:
    """When the canonical Profile Card is empty, the deprecated raw-facts
    fallback runs and profile_source = 'raw_facts'."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)

    result = inject_per_turn(
        ChatContext(),
        user_text="hi",
        session_id="s1",
        turn_index=0,
    )

    assert result.profile_attrs_count == 0
    assert result.profile_source == "raw_facts"
    assert result.topic_content_id is None
    assert result.topic_attrs_count == 0


def test_inject_per_turn_writes_lens_log(tmp_path, monkeypatch) -> None:
    """inject_per_turn writes to lens_log and returns the InjectResult bundle."""
    import sqlite3

    import knowledge.session_store as store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    db = tmp_path / "test_inject.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(ustore, "DB_PATH", db)

    store.create_session("s1", db_path=db)

    chat_ctx = ChatContext()
    result = inject_per_turn(
        chat_ctx,
        user_text="summarise this article",
        session_id="s1",
        turn_index=0,
        topic="RAG retrieval",
    )

    # Returns the bundle the tracing layer needs
    assert result.lens_name in {
        "applicability",
        "explore",
        "critical",
        "connection",
        "teaching",
    }
    assert result.chosen_by in {"override", "inferred", "default"}
    assert result.facts_count == 0  # no facts in DB
    assert result.composed_message  # non-empty system message text

    # lens_log row written
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT lens, chosen_by FROM lens_log WHERE session_id = 's1'"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0][0] == result.lens_name
    assert rows[0][1] == "default"  # no override, no facts in DB → default

    # ChatContext got a system message
    # (LiveKit ChatContext API may vary; check that .items has at least one entry)
    assert len(chat_ctx.items) >= 1


def _ctx_text(chat_ctx) -> str:
    def _to_text(c) -> str:
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_to_text(x) for x in c)
        return str(c or "")

    return "\n".join(_to_text(getattr(item, "content", "")) for item in chat_ctx.items)


def test_inject_per_turn_skips_lens_message_when_flag_off(
    tmp_path, monkeypatch
) -> None:
    """MEMORY_LENS_ENABLED=false: no lens system message injected, regardless
    of which profile path runs. Topic / Profile Card still flow through."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    monkeypatch.setenv("MEMORY_LENS_ENABLED", "false")

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)
    from knowledge import profile_processor

    monkeypatch.setattr(profile_processor, "schedule_regeneration", lambda p: None)

    ustore.apply_profile_diff(
        {"role": "data scientist"},
        source_fact_ids=[1],
        generator_version="v1.0",
        db_path=sdb,
    )

    chat_ctx = ChatContext()
    inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    full = _ctx_text(chat_ctx)
    # Profile Card still injected
    assert "User profile" in full
    assert "data scientist" in full
    # Lens applicability instruction body MUST NOT appear
    assert "user's role" not in full.lower()
    assert "Apply the user" not in full


def test_inject_per_turn_skips_raw_facts_path_when_flag_off(
    tmp_path, monkeypatch
) -> None:
    """Flag off + empty Profile Card: deprecated raw-facts fallback is
    short-circuited too. No 'Relevant about you:' block; no touch_fact."""
    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    monkeypatch.setenv("MEMORY_LENS_ENABLED", "false")

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)

    # Raw fact only, no profile_attrs row → would normally hit raw-facts fallback
    ustore.add_fact("role", "data engineer", db_path=sdb)

    chat_ctx = ChatContext()
    result = inject_per_turn(
        chat_ctx,
        user_text="how does this apply to my work?",
        session_id="s1",
        turn_index=0,
    )

    full = _ctx_text(chat_ctx)
    # Raw fact must NOT have been pulled into a lens message
    assert "data engineer" not in full
    assert "Relevant about you:" not in full
    assert result.profile_source == "none"
    assert result.facts_count == 0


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
    them. The pre-refactor inline code hard-coded role="assistant"; the
    refactored loop's if/elif/else dispatch must preserve the Qwen path."""
    import knowledge.session_store as sstore

    from agent.memory.context import build_chat_context

    sdb = tmp_path / "sessions.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    sstore.create_session("seed", db_path=sdb)

    chat_ctx = build_chat_context(system_as_user=True)
    roles = [getattr(m, "role", None) for m in chat_ctx.items]
    # Assistant-role messages from the pure prefix must land as `user`.
    assert roles == ["user"]


def test_inject_per_turn_writes_disabled_to_lens_log_when_flag_off(
    tmp_path, monkeypatch
) -> None:
    """Observability preserved: lens_log row is still written, marked as disabled."""
    import sqlite3

    import knowledge.session_store as sstore
    import knowledge.store as raw_store
    import knowledge.user_store as ustore

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    monkeypatch.setenv("MEMORY_LENS_ENABLED", "false")

    sdb = tmp_path / "sessions.db"
    rdb = tmp_path / "raw.db"
    monkeypatch.setattr(sstore, "DB_PATH", sdb)
    monkeypatch.setattr(ustore, "DB_PATH", sdb)
    monkeypatch.setattr(raw_store, "DB_PATH", rdb)

    sstore.create_session("s1", db_path=sdb)

    result = inject_per_turn(
        ChatContext(),
        user_text="summarise this article",
        session_id="s1",
        turn_index=0,
    )

    assert result.lens_name == "disabled"
    assert result.chosen_by == "disabled"

    conn = sqlite3.connect(sdb)
    try:
        rows = conn.execute(
            "SELECT lens, chosen_by FROM lens_log WHERE session_id = 's1'"
        ).fetchall()
    finally:
        conn.close()
    assert rows == [("disabled", "disabled")]
