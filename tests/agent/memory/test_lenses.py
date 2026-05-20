# tests/agent/memory/test_lenses.py


def test_load_lenses_returns_all_five() -> None:
    from agent.memory.lenses import load_lenses

    lenses = load_lenses()
    assert set(lenses.keys()) == {
        "applicability",
        "explore",
        "critical",
        "connection",
        "teaching",
    }


def test_load_lenses_applicability_shape() -> None:
    from agent.memory.lenses import load_lenses

    lens = load_lenses()["applicability"]
    assert lens.name == "applicability"
    assert "role" in lens.relation_filter
    assert "project" in lens.relation_filter
    assert "go broad" not in lens.triggers
    assert lens.suppresses_profile is False
    assert "user's role" in lens.instruction.lower()


def test_load_lenses_explore_suppresses_profile() -> None:
    from agent.memory.lenses import load_lenses

    lens = load_lenses()["explore"]
    assert lens.suppresses_profile is True
    assert lens.relation_filter == ["curiosity"]


def test_load_lenses_applicability_no_mechanical_opener() -> None:
    """Applicability lens must NOT mandate an explicit acknowledgement phrase."""
    from agent.memory.lenses import load_lenses

    lenses = load_lenses()
    instruction = lenses["applicability"].instruction
    assert "ACKNOWLEDGE" not in instruction
    assert "Given your" not in instruction
    assert "Tied to your" not in instruction
    # Positive scope qualifier — instruction only fires on substantive turns
    assert "substantive question or request" in instruction
    # Priming intent — silently apply, do not announce
    assert "silently" in instruction
    assert "Do not announce" in instruction


def test_load_lenses_connection_cite_rule_preserved() -> None:
    """Connection lens still requires explicit cross-reference citation."""
    from agent.memory.lenses import load_lenses

    lenses = load_lenses()
    assert "CITE" in lenses["connection"].instruction


def test_get_default_lens() -> None:
    from agent.memory.lenses import get_default_lens

    assert get_default_lens() == "applicability"


def test_pick_lens_explicit_override_explore() -> None:
    from agent.memory.lenses import pick_lens

    lens, chosen_by = pick_lens(
        user_text="go broad on this article",
        facts=[],
        topic=None,
    )
    assert lens.name == "explore"
    assert chosen_by == "override"


def test_pick_lens_explicit_override_critical() -> None:
    from agent.memory.lenses import pick_lens

    lens, chosen_by = pick_lens(
        user_text="be critical of this paper",
        facts=[],
        topic=None,
    )
    assert lens.name == "critical"
    assert chosen_by == "override"


def test_pick_lens_default_when_no_match() -> None:
    from agent.memory.lenses import pick_lens

    lens, chosen_by = pick_lens(
        user_text="summarise this article",
        facts=[],
        topic=None,
    )
    assert lens.name == "applicability"
    assert chosen_by == "default"


def _make_fact(relation: str, obj: str):
    """Test helper — builds a FactRow with sensible defaults."""
    from datetime import datetime, timezone

    from knowledge.session_store import FactRow

    now = datetime.now(tz=timezone.utc)
    return FactRow(
        id=1,
        subject="user",
        relation=relation,
        object=obj,
        weight=1.0,
        source="user",
        created_at=now,
        last_used_at=None,
        valid_from=now,
        valid_to=None,
    )


def test_pick_lens_inferred_from_project_facet() -> None:
    """Substring match (fact.object is a substring of the topic) → applicability."""
    from agent.memory.lenses import pick_lens

    facts = [_make_fact("project", "dbt ingestion redesign")]
    lens, chosen_by = pick_lens(
        user_text="summarise this RAG article",
        facts=facts,
        topic="rebuilding our dbt ingestion redesign pipeline",
    )
    assert lens.name == "applicability"
    assert chosen_by == "inferred"


def test_pick_lens_inferred_from_curiosity_only() -> None:
    from agent.memory.lenses import pick_lens

    facts = [_make_fact("curiosity", "LLM evals")]
    lens, chosen_by = pick_lens(
        user_text="summarise this article",
        facts=facts,
        topic="evaluating LLM evals at scale",
    )
    assert lens.name == "explore"
    assert chosen_by == "inferred"


def test_pick_lens_override_takes_precedence_over_inference() -> None:
    """Even if a fact matches the topic, an explicit trigger phrase wins."""
    from agent.memory.lenses import pick_lens

    facts = [_make_fact("project", "dbt redesign")]
    lens, chosen_by = pick_lens(
        user_text="go broad on this — what's interesting in dbt redesign?",
        facts=facts,
        topic="dbt redesign",
    )
    assert lens.name == "explore"
    assert chosen_by == "override"


def test_pick_lens_no_topic_falls_through_to_default() -> None:
    """When topic is None and no override, returns default."""
    from agent.memory.lenses import pick_lens

    facts = [_make_fact("project", "dbt redesign")]
    lens, chosen_by = pick_lens(
        user_text="hello",
        facts=facts,
        topic=None,
    )
    assert lens.name == "applicability"
    assert chosen_by == "default"


def test_pick_lens_case_insensitive_override() -> None:
    from agent.memory.lenses import pick_lens

    lens, chosen_by = pick_lens(
        user_text="GO BROAD on this",
        facts=[],
        topic=None,
    )
    assert lens.name == "explore"
    assert chosen_by == "override"


def test_pick_lens_returns_disabled_when_flag_off(monkeypatch) -> None:
    """MEMORY_LENS_ENABLED=false short-circuits pick_lens to a passthrough sentinel."""
    from agent.memory.lenses import pick_lens

    monkeypatch.setenv("MEMORY_LENS_ENABLED", "false")
    lens, chosen_by = pick_lens("anything", [], None)
    assert lens.name == "disabled"
    assert lens.instruction == ""
    assert lens.suppresses_profile is False
    assert chosen_by == "disabled"


def test_pick_lens_returns_normal_when_flag_unset(monkeypatch) -> None:
    """Default (flag absent) preserves current behaviour."""
    from agent.memory.lenses import pick_lens

    monkeypatch.delenv("MEMORY_LENS_ENABLED", raising=False)
    lens, chosen_by = pick_lens("anything", [], None)
    assert lens.name != "disabled"
    assert chosen_by == "default"


def test_pick_lens_returns_normal_when_flag_explicitly_true(monkeypatch) -> None:
    from agent.memory.lenses import pick_lens

    monkeypatch.setenv("MEMORY_LENS_ENABLED", "true")
    lens, chosen_by = pick_lens("anything", [], None)
    assert lens.name != "disabled"
