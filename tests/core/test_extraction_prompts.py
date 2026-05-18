# tests/core/test_extraction_prompts.py


def test_v4_extraction_prompt_contains_topic_card_section() -> None:
    """v4 adds a `## Topic Card` JSON block on top of v3's sections."""
    from core.extraction_prompts import get_prompt

    body = get_prompt("v4")
    assert "## Topic Card" in body
    # Every TOPIC_ATTRIBUTES key should be present in the template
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
    from core.extraction_prompts import get_prompt

    body = get_prompt("v3")
    assert "## Topic Card" not in body
