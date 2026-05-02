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
        _fact(6, "constraint", "weekend-only"),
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
