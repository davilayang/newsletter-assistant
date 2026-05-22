# tests/agent/memory/test_response_policy.py

import pytest

_FULL_TOPIC = {
    "title": "Article X",
    "core_mechanism": "the X mechanism",
    "best_example": "best ex",
    "second_example": "second ex",
    "main_tension": "the central tension",
    "transferable_pattern": "smallest_transferable_loop",
    "candidate_tie_backs": ["tie-back A", "tie-back B"],
}


@pytest.mark.parametrize(
    "intent, expected_angle, expected_anchor, expected_move",
    [
        (
            "applicability",
            "apply",
            "smallest_transferable_loop",
            "guided_reading",
        ),
        ("focus", "reduce", "the X mechanism", "drill_down"),
        ("mechanism", "explain", "the X mechanism", "paraphrase_check"),
        ("comparison", "compare", "the central tension", "drill_down"),
        ("critique", "critique", "the central tension", "drill_down"),
        ("connection", "tie_back", "tie-back A", "tie_back"),
    ],
)
def test_select_response_policy_full_topic(
    intent: str,
    expected_angle: str,
    expected_anchor: str,
    expected_move: str,
) -> None:
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(intent, topic_card=_FULL_TOPIC, profile_card={})
    assert policy.opening_angle == expected_angle
    assert policy.hook_anchor == expected_anchor
    assert policy.next_move_type == expected_move


def test_select_response_policy_no_topic() -> None:
    """Empty topic → opening_angle from intent, hook_anchor = ''."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "applicability", topic_card={}, profile_card={"role": "x"}
    )
    assert policy.opening_angle == "apply"
    assert policy.hook_anchor == ""


def test_select_response_policy_no_profile() -> None:
    """Empty profile does not gate policy selection."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "applicability", topic_card=_FULL_TOPIC, profile_card={}
    )
    assert policy.opening_angle == "apply"
    assert policy.hook_anchor == "smallest_transferable_loop"


def test_select_response_policy_topic_missing_primary_falls_back() -> None:
    """When the rule's primary attribute is missing/empty but the Topic
    Card has other content, `hook_anchor` falls back through
    `core_mechanism` → `best_example` → `title` instead of degrading
    to a context-free `''`."""
    from agent.memory.response_policy import select_response_policy

    # `applicability` wants `transferable_pattern`; missing here.
    # `core_mechanism` is the next fallback → picked.
    policy = select_response_policy(
        "applicability",
        topic_card={"title": "Article X", "core_mechanism": "the X mechanism"},
        profile_card={},
    )
    assert policy.opening_angle == "apply"
    assert policy.hook_anchor == "the X mechanism"
    assert policy.next_move_type == "guided_reading"


def test_select_response_policy_topic_falls_back_to_title_only() -> None:
    """All higher-priority fallbacks empty → `title` is the final
    non-empty anchor before giving up to `''`."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "applicability",
        topic_card={"title": "X"},  # ONLY title — no mechanism, no example
        profile_card={},
    )
    assert policy.hook_anchor == "X"


def test_select_response_policy_topic_all_attrs_empty_returns_empty() -> None:
    """Topic Card present but every attribute empty → `''`."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "applicability",
        topic_card={"title": "", "core_mechanism": "", "best_example": ""},
        profile_card={},
    )
    assert policy.hook_anchor == ""


def test_select_response_policy_connection_handles_empty_tie_backs() -> None:
    """`candidate_tie_backs` absent or empty → hook_anchor=''."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "connection",
        topic_card={"candidate_tie_backs": []},
        profile_card={},
    )
    assert policy.opening_angle == "tie_back"
    assert policy.hook_anchor == ""


def test_select_response_policy_connection_picks_first_tie_back() -> None:
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "connection",
        topic_card={"candidate_tie_backs": ["first", "second"]},
        profile_card={},
    )
    assert policy.hook_anchor == "first"


def test_select_response_policy_unknown_intent_falls_back_to_explain() -> None:
    """Defensive: an unexpected intent label gets a sane default
    (matches the intent classifier's own fallback)."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "??? unknown ???", topic_card=_FULL_TOPIC, profile_card={}
    )
    assert policy.opening_angle == "explain"
    assert policy.next_move_type == "paraphrase_check"


# ---------------------------------------------------------------------------
# Fallback A — topic_content_id propagation + compose_policy_message rendering
# ---------------------------------------------------------------------------


def test_select_response_policy_propagates_topic_content_id() -> None:
    """topic_content_id passed through as-is so compose_policy_message can
    name the source tool unambiguously on drill_down turns."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy(
        "focus",
        topic_card=_FULL_TOPIC,
        profile_card={},
        topic_content_id="medium:abc123",
    )
    assert policy.topic_content_id == "medium:abc123"


def test_select_response_policy_topic_content_id_defaults_to_none() -> None:
    """Omitting the kwarg keeps prior behaviour — no implicit value."""
    from agent.memory.response_policy import select_response_policy

    policy = select_response_policy("focus", topic_card=_FULL_TOPIC, profile_card={})
    assert policy.topic_content_id is None


def test_compose_policy_message_drill_down_with_content_id_names_tool() -> None:
    """Drill-down + a known content_id → the policy directive names the
    tool and arg unambiguously (Bug #4 Fallback A)."""
    from agent.memory.response_policy import (
        ResponsePolicy,
        compose_policy_message,
    )

    policy = ResponsePolicy(
        opening_angle="reduce",
        hook_anchor="the X mechanism",
        next_move_type="drill_down",
        topic_content_id="medium:abc123",
    )
    msg = compose_policy_message(policy)
    assert (
        'Next move: drill_down via ask_about_content(content_id="medium:abc123")' in msg
    )


def test_compose_policy_message_drill_down_without_content_id_stays_bare() -> None:
    """No content_id available → directive stays bare (caller will hunt)."""
    from agent.memory.response_policy import (
        ResponsePolicy,
        compose_policy_message,
    )

    policy = ResponsePolicy(
        opening_angle="reduce",
        hook_anchor="the X mechanism",
        next_move_type="drill_down",
        topic_content_id=None,
    )
    msg = compose_policy_message(policy)
    assert "Next move: drill_down." in msg
    assert "ask_about_content" not in msg


def test_compose_policy_message_non_drill_down_ignores_content_id() -> None:
    """topic_content_id present but next_move_type≠drill_down → don't
    inject the tool name (no over-reach beyond drill_down turns)."""
    from agent.memory.response_policy import (
        ResponsePolicy,
        compose_policy_message,
    )

    policy = ResponsePolicy(
        opening_angle="explain",
        hook_anchor="the X mechanism",
        next_move_type="paraphrase_check",
        topic_content_id="medium:abc123",
    )
    msg = compose_policy_message(policy)
    assert "Next move: paraphrase_check." in msg
    assert "ask_about_content" not in msg
