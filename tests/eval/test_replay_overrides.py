# tests/eval/test_replay_overrides.py
# Contract for `eval.session_replays.overrides` — reclassify_intent + rotate_anchor.

from dataclasses import replace

from core.prompts.composers import ResponsePolicy
from eval.session_replays.overrides import (
    drop_topic_card,
    reclassify_intent,
    rotate_anchor,
)
from eval.session_replays.session import ReplayTurn


def _make_turn(
    *,
    ordinal: int = 0,
    user_text: str = "what about that",
    intent: str = "mechanism",
    hook_anchor: str = "anchor-A",
    topic_content_id: str | None = "cid-1",
    topic_card: dict | None = None,
) -> ReplayTurn:
    return ReplayTurn(
        id=f"turn_{ordinal}",
        ordinal=ordinal,
        user_text=user_text,
        topic_content_id=topic_content_id,
        topic_prompt_label="v5" if topic_content_id else None,
        topic_card=topic_card
        if topic_card is not None
        else {
            "core_mechanism": "anchor-A",
            "best_example": "anchor-B",
            "title": "anchor-C",
        },
        profile_card={},
        policy=ResponsePolicy(
            opening_angle="explain",
            hook_anchor=hook_anchor,
            next_move_type="paraphrase_check",
            topic_content_id=topic_content_id,
        ),
        intent=intent,
        recorded_response="recorded",
    )


# ── reclassify_intent ────────────────────────────────────────────────────────


def test_reclassify_changes_intent_when_predicate_fires() -> None:
    turns = [
        _make_turn(ordinal=0, user_text="tell me something else"),
        _make_turn(ordinal=1, user_text="how does it work"),
    ]
    override = reclassify_intent(
        predicate=lambda t: "something else" in t.user_text.lower(),
        new_intent="applicability",
    )
    out = override(turns)
    assert out[0].intent == "applicability"
    assert out[1].intent == "mechanism"  # untouched


def test_reclassify_reselects_policy_for_new_intent() -> None:
    # `applicability` rule → opening_angle=apply, anchor from transferable_pattern
    turns = [
        _make_turn(
            user_text="show me an example",
            topic_card={
                "transferable_pattern": "the loop",
                "core_mechanism": "the mech",
            },
        ),
    ]
    override = reclassify_intent(lambda t: True, "applicability")
    out = override(turns)
    assert out[0].policy.opening_angle == "apply"
    assert out[0].policy.hook_anchor == "the loop"
    assert out[0].policy.next_move_type == "guided_reading"


def test_reclassify_preserves_topic_content_id_in_policy() -> None:
    turns = [_make_turn(topic_content_id="cid-77")]
    out = reclassify_intent(lambda t: True, "applicability")(turns)
    assert out[0].policy.topic_content_id == "cid-77"


def test_reclassify_empty_turn_list_returns_empty() -> None:
    assert reclassify_intent(lambda t: True, "explore")([]) == []


# ── rotate_anchor ────────────────────────────────────────────────────────────


def test_rotate_anchor_leaves_short_run_untouched() -> None:
    # Two consecutive same anchors with max_consecutive=2 — no rotation.
    turns = [
        _make_turn(ordinal=0, hook_anchor="anchor-A"),
        _make_turn(ordinal=1, hook_anchor="anchor-A"),
    ]
    out = rotate_anchor(max_consecutive=2)(turns)
    assert [t.policy.hook_anchor for t in out] == ["anchor-A", "anchor-A"]


def test_rotate_anchor_fires_on_third_consecutive_repeat() -> None:
    turns = [_make_turn(ordinal=i, hook_anchor="anchor-A") for i in range(4)]
    out = rotate_anchor(max_consecutive=2)(turns)
    anchors = [t.policy.hook_anchor for t in out]
    assert anchors[:2] == ["anchor-A", "anchor-A"]
    # Turn 2 (3rd same anchor in a row) → rotated to next available
    assert anchors[2] != "anchor-A"
    # Turn 3 must also not be "anchor-A" — rotation has to actually break
    # the lock, not bounce back to the locked term after one detour.
    assert anchors[3] != "anchor-A"


def test_rotate_anchor_walks_fallback_priority() -> None:
    # Topic card with three attrs — rotation picks core_mechanism first,
    # then best_example, then title.
    turns = [
        _make_turn(
            ordinal=i,
            hook_anchor="external-A",  # not in topic card
            topic_card={
                "core_mechanism": "mech",
                "best_example": "ex",
                "title": "ttl",
            },
        )
        for i in range(4)
    ]
    out = rotate_anchor(max_consecutive=2)(turns)
    anchors = [t.policy.hook_anchor for t in out]
    # First two: original. Third onwards: rotation chooses next unused.
    assert anchors[0] == "external-A"
    assert anchors[1] == "external-A"
    assert anchors[2] in {"mech", "ex", "ttl"}
    assert anchors[2] != "external-A"


def test_rotate_anchor_resets_run_state_on_content_change() -> None:
    # Two contents back-to-back; lock-in counter must restart.
    turns = [
        _make_turn(ordinal=0, hook_anchor="A", topic_content_id="cid-1"),
        _make_turn(ordinal=1, hook_anchor="A", topic_content_id="cid-1"),
        _make_turn(ordinal=2, hook_anchor="A", topic_content_id="cid-2"),
        _make_turn(ordinal=3, hook_anchor="A", topic_content_id="cid-2"),
    ]
    out = rotate_anchor(max_consecutive=2)(turns)
    # Neither pair exceeds max_consecutive within its own content → no rotation
    assert [t.policy.hook_anchor for t in out] == ["A", "A", "A", "A"]


def test_rotate_anchor_does_nothing_when_topic_card_empty() -> None:
    turns = [_make_turn(ordinal=i, hook_anchor="A", topic_card={}) for i in range(5)]
    out = rotate_anchor(max_consecutive=2)(turns)
    # No fallback values available → original anchors preserved
    assert all(t.policy.hook_anchor == "A" for t in out)


def test_rotate_anchor_preserves_other_policy_fields() -> None:
    turns = [
        replace(
            _make_turn(ordinal=i, hook_anchor="A"),
            policy=ResponsePolicy(
                opening_angle="reduce",
                hook_anchor="A",
                next_move_type="drill_down",
                topic_content_id="cid-1",
            ),
        )
        for i in range(3)
    ]
    out = rotate_anchor(max_consecutive=2)(turns)
    # Rotation only touches hook_anchor — angle, next_move, content_id stable
    assert out[2].policy.opening_angle == "reduce"
    assert out[2].policy.next_move_type == "drill_down"
    assert out[2].policy.topic_content_id == "cid-1"


# ── drop_topic_card ──────────────────────────────────────────────────────────


def test_drop_topic_card_blanks_card_and_reselects_empty_anchor() -> None:
    # The card-OFF branch of the topic-card worthiness ablation: blank the
    # Topic Card so `_per_turn_injection` emits no Topic message, forcing the
    # agent to reach for source-verified retrieval instead of the thin card.
    turns = [_make_turn(ordinal=i) for i in range(3)]
    out = drop_topic_card()(turns)
    assert all(t.topic_card == {} for t in out)
    # The recorded policy's hook_anchor is a Topic Card value — must be
    # re-selected with the blanked card so no topic concept leaks back in
    # through the policy line replay still injects.
    assert all(t.policy.hook_anchor == "" for t in out)
    # Non-topic per-turn state is untouched.
    assert out[0].profile_card == turns[0].profile_card
    assert out[0].user_text == turns[0].user_text
    assert out[0].intent == turns[0].intent
