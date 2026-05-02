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


def test_load_lenses_visibility_rules_in_applicability_and_connection() -> None:
    """Acknowledgement-of-facts pattern lives in applicability + connection."""
    from agent.memory.lenses import load_lenses

    lenses = load_lenses()
    assert "ACKNOWLEDGE" in lenses["applicability"].instruction
    assert "CITE" in lenses["connection"].instruction


def test_get_default_lens() -> None:
    from agent.memory.lenses import get_default_lens

    assert get_default_lens() == "applicability"
