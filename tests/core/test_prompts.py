# tests/core/test_prompts.py

import pytest

from core.prompts import PROMPT_LABELS, discover_labels, get_prompt


def test_v4_extraction_prompt_contains_topic_card_section() -> None:
    """v4 adds a `## Topic Card` JSON block on top of v3's sections."""
    body = get_prompt("extraction", "v4")
    assert "## Topic Card" in body
    for key in (
        "title",
        "core_mechanism",
        "best_example",
        "second_example",
        "main_tension",
        "transferable_pattern",
        "candidate_tie_backs",
    ):
        assert f'"{key}"' in body, f"missing key in v4 template: {key}"


def test_v3_prompt_unchanged_does_not_contain_topic_card() -> None:
    """Old extractions under v3 stay as-is — Topic Card is v4-only."""
    body = get_prompt("extraction", "v3")
    assert "## Topic Card" not in body


def test_main_agent_v1_loads_with_design_notes_stripped() -> None:
    """main_agent/v1.md has a design-notes header; loader strips it before the body."""
    body = get_prompt("main_agent", "v1")
    assert body.startswith("You are a personal reading assistant")
    assert "design notes" not in body.lower()


def test_current_meta_label_resolves_via_settings(monkeypatch) -> None:
    """`label='current'` looks up the family-specific Settings field."""
    from core import config as core_config

    monkeypatch.setattr(core_config.settings, "main_agent_prompt_label", "v1")
    assert get_prompt("main_agent", "current") == get_prompt("main_agent", "v1")

    monkeypatch.setattr(core_config.settings, "extraction_prompt_label", "v4")
    assert get_prompt("extraction", "current") == get_prompt("extraction", "v4")


def test_unknown_label_raises_keyerror() -> None:
    with pytest.raises(KeyError, match="extraction"):
        get_prompt("extraction", "v999")
    with pytest.raises(KeyError, match="main_agent"):
        get_prompt("main_agent", "does_not_exist")


def test_discover_labels_main_agent_contains_v1() -> None:
    """Guards against accidental deletion of the only shipped main_agent prompt."""
    assert "v1" in discover_labels("main_agent")


def test_discover_labels_extraction_contains_full_history() -> None:
    """Guards against accidental deletion of legacy extraction prompts."""
    labels = discover_labels("extraction")
    for label in ("v0_legacy", "v1", "v2", "v3", "v4"):
        assert label in labels, f"missing extraction label: {label}"


def test_prompt_labels_includes_current_meta_label() -> None:
    """`PROMPT_LABELS[family]` exposes the `"current"` meta-label."""
    assert "current" in PROMPT_LABELS["main_agent"]
    assert "current" in PROMPT_LABELS["extraction"]
