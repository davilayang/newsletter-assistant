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
    from knowledge.session_store import FactRow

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


def test_inject_per_turn_writes_lens_log(tmp_path, monkeypatch) -> None:
    """inject_per_turn writes to lens_log and returns the InjectResult bundle."""
    import sqlite3

    import knowledge.session_store as store

    from agent.memory.context import inject_per_turn
    from livekit.agents import ChatContext

    db = tmp_path / "test_inject.db"
    monkeypatch.setattr(store, "DB_PATH", db)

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
