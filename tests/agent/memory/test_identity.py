# tests/agent/memory/test_identity.py
# Unit tests for the L1 identity strip — Phase 2.1.

from datetime import datetime, timezone

from agent.memory.identity import (
    Identity,
    build_l1_strip,
    resolve_identity,
)
from knowledge.session_store import FactRow


def _fact(
    *,
    relation: str,
    obj: str,
    weight: float = 1.0,
    last_used_at: datetime | None = None,
    created_at: datetime | None = None,
    fact_id: int = 0,
) -> FactRow:
    return FactRow(
        id=fact_id,
        subject="user",
        relation=relation,
        object=obj,
        weight=weight,
        source="user",
        created_at=created_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
        last_used_at=last_used_at,
        valid_from=created_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
        valid_to=None,
    )


# ── resolve_identity ────────────────────────────────────────────────────────


def test_resolve_picks_top_role_and_project_by_weight() -> None:
    facts = [
        _fact(relation="role", obj="data scientist", weight=0.5, fact_id=1),
        _fact(relation="role", obj="data engineer", weight=1.0, fact_id=2),
        _fact(relation="project", obj="newsletter agent", weight=1.0, fact_id=3),
        _fact(relation="expertise", obj="airflow", weight=1.0, fact_id=4),
    ]
    identity = resolve_identity(facts, user_name="Chih")
    assert identity.user_name == "Chih"
    assert identity.user_role == "data engineer"
    assert identity.current_focus == "newsletter agent"


def test_resolve_breaks_weight_ties_by_recency() -> None:
    older = _fact(
        relation="role",
        obj="older role",
        weight=1.0,
        last_used_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        fact_id=1,
    )
    newer = _fact(
        relation="role",
        obj="newer role",
        weight=1.0,
        last_used_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
        fact_id=2,
    )
    identity = resolve_identity([older, newer])
    assert identity.user_role == "newer role"


def test_resolve_with_no_facts_returns_all_none() -> None:
    identity = resolve_identity([])
    assert identity == Identity(user_name=None, user_role=None, current_focus=None)


def test_resolve_user_name_empty_string_is_none() -> None:
    """Empty Settings.user_name should normalise to None — no `for ` empty name."""
    identity = resolve_identity([], user_name="")
    assert identity.user_name is None


# ── build_l1_strip ──────────────────────────────────────────────────────────


def test_strip_full_profile() -> None:
    identity = Identity(
        user_name="Chih",
        user_role="data engineer",
        current_focus="building a voice agent",
    )
    strip = build_l1_strip(identity)
    assert strip == (
        "You are a personal thinking partner for Chih. "
        "They are a data engineer. "
        "Right now their main focus is building a voice agent."
    )


def test_strip_role_only_no_name() -> None:
    identity = Identity(
        user_name=None,
        user_role="data engineer",
        current_focus=None,
    )
    strip = build_l1_strip(identity)
    assert (
        strip
        == "You are a personal thinking partner for someone whose role is data engineer."
    )


def test_strip_focus_only_no_role() -> None:
    """Focus alone is enough to skip the cold-start collapse."""
    identity = Identity(
        user_name=None,
        user_role=None,
        current_focus="voice agent",
    )
    strip = build_l1_strip(identity)
    assert "Right now their main focus is voice agent." in strip
    # First sentence collapses to the bare partner intro.
    assert strip.startswith("You are a personal thinking partner.")


def test_strip_name_and_focus_only() -> None:
    identity = Identity(
        user_name="Chih",
        user_role=None,
        current_focus="voice agent",
    )
    strip = build_l1_strip(identity)
    assert strip == (
        "You are a personal thinking partner for Chih. "
        "Right now their main focus is voice agent."
    )


def test_strip_cold_start_when_role_and_focus_missing() -> None:
    """No role and no focus → cold-start variant; do not fabricate persona."""
    identity = Identity(user_name=None, user_role=None, current_focus=None)
    strip = build_l1_strip(identity)
    assert "don't know much" in strip
    assert "ask naturally" in strip


def test_strip_cold_start_even_with_name_only() -> None:
    """Name without role/focus is still cold-start — name alone isn't enough
    to claim identity context."""
    identity = Identity(user_name="Chih", user_role=None, current_focus=None)
    strip = build_l1_strip(identity)
    assert "don't know much" in strip
