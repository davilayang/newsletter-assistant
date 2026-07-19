# eval/replay/overrides.py
# Composable transforms over a list of ReplayTurns. Each override is a
# `list[ReplayTurn] -> list[ReplayTurn]` function; `run_ab` applies them
# in order before assembling messages. Cross-turn awareness (e.g.,
# rotate-when-same-anchor-repeats-N×) is why overrides act on the whole
# list, not turn-by-turn.
#
# Reusable card-ablation pattern (used by `card_ablation_probe.py`):
# `drop_topic_card` is the card-OFF arm for the Topic Card. Siblings for other
# card experiments are cheap copies —
#   - drop_profile_card: `replace(t, profile_card={})` for every turn. No policy
#     re-selection needed (unlike drop_topic_card) — the Profile Card doesn't
#     drive the response-policy `hook_anchor`, so blanking it can't leak back
#     through the policy line.
#   - demote-to-context (Lever A): re-inject the card at a *lower* authority
#     (a user-role block) instead of dropping it, to test the system-role
#     authority-inversion hypothesis without removing the card's content.

from collections.abc import Callable
from dataclasses import replace

from core.prompts.composers import (
    HOOK_ANCHOR_FALLBACKS,
    ResponsePolicy,
    select_response_policy,
)

from .session import ReplayTurn

TurnOverride = Callable[[list[ReplayTurn]], list[ReplayTurn]]


def drop_topic_card() -> TurnOverride:
    """Card-OFF branch of the Topic-Card worthiness ablation.

    Blank each turn's Topic Card AND re-select its policy against the empty
    card. Blanking alone is not enough: the recorded policy's `hook_anchor`
    is itself a Topic Card value, so replay's policy line would leak the card
    back in. Re-selecting with no card reproduces what production's policy
    layer emitted on a card-less turn — an empty anchor. Intent and Profile
    Card are preserved, so the only variable removed is the topic hook.
    """

    def transform(turns: list[ReplayTurn]) -> list[ReplayTurn]:
        return [
            replace(
                t,
                topic_card={},
                policy=select_response_policy(
                    t.intent,
                    topic_card={},
                    profile_card=t.profile_card,
                    topic_content_id=t.topic_content_id,
                ),
            )
            for t in turns
        ]

    return transform


def _reselect_with_intent(turn: ReplayTurn, new_intent: str) -> ReplayTurn:
    """Re-run `select_response_policy` for `turn` with a new intent.

    Topic Card, Profile Card, and topic_content_id stay the same — the
    only knob changed is the intent label. The resulting policy follows
    the same `_RULES` lookup production uses.
    """
    new_policy = select_response_policy(
        new_intent,
        topic_card=turn.topic_card,
        profile_card=turn.profile_card,
        topic_content_id=turn.topic_content_id,
    )
    return replace(turn, intent=new_intent, policy=new_policy)


def reclassify_intent(
    predicate: Callable[[ReplayTurn], bool],
    new_intent: str,
) -> TurnOverride:
    """For turns where `predicate(turn)` is True, change the intent and
    re-select the policy. Other turns pass through untouched.

    Use case: hypothesis-test "what if the intent classifier emitted
    `explore` for 'tell me something else' / 'what else' style turns" —
    `predicate=lambda t: any(p in t.user_text.lower() for p in [...])`,
    `new_intent="explore"`.
    """

    def transform(turns: list[ReplayTurn]) -> list[ReplayTurn]:
        return [
            _reselect_with_intent(t, new_intent) if predicate(t) else t for t in turns
        ]

    return transform


def _next_anchor_for(turn: ReplayTurn, used_anchors: set[str]) -> str:
    """Pick the highest-priority Topic Card attribute not yet used.

    Walks `HOOK_ANCHOR_FALLBACKS` (core_mechanism → best_example →
    title) and returns the first value not in `used_anchors`. Returns
    the current anchor unchanged if every fallback is empty or already
    used — better to repeat than to emit a blank.
    """
    for key in HOOK_ANCHOR_FALLBACKS:
        raw = turn.topic_card.get(key)
        if not raw:
            continue
        value = raw[0] if isinstance(raw, list) else raw
        value = str(value)
        if value and value not in used_anchors:
            return value
    return turn.policy.hook_anchor


def rotate_anchor(*, max_consecutive: int = 2) -> TurnOverride:
    """When the same `hook_anchor` repeats more than `max_consecutive`
    turns in a row on the same content, rotate to the next-best unused
    Topic Card attribute.

    Use case: the lock-in symptom — production policy_log shows the
    same anchor on 13/21 turns. This override hypothesises that
    forcing rotation breaks the lock without prompt changes.
    """

    def transform(turns: list[ReplayTurn]) -> list[ReplayTurn]:
        out: list[ReplayTurn] = []
        # Track the INPUT anchor run (what production fed in) separately from
        # the emitted anchor. If we only tracked the emitted anchor, a single
        # rotation would reset run_count to 1 and the very next turn — still
        # carrying the same input anchor — would bounce back to the locked
        # term. Tracking input keeps rotation engaged for the full duration of
        # the production lock.
        input_run_anchor: str | None = None
        input_run_count = 0
        used_anchors: set[str] = set()
        current_cid: str | None = None
        for t in turns:
            # Reset rotation state when the active content changes —
            # lock-in is per-content, not per-session.
            if t.topic_content_id != current_cid:
                current_cid = t.topic_content_id
                input_run_anchor = None
                input_run_count = 0
                used_anchors = set()

            anchor = t.policy.hook_anchor
            if anchor and anchor == input_run_anchor:
                input_run_count += 1
            else:
                input_run_anchor = anchor
                input_run_count = 1

            if anchor:
                used_anchors.add(anchor)

            if input_run_count > max_consecutive and t.topic_card:
                new_anchor = _next_anchor_for(t, used_anchors)
                if new_anchor != anchor:
                    new_policy = ResponsePolicy(
                        opening_angle=t.policy.opening_angle,
                        hook_anchor=new_anchor,
                        next_move_type=t.policy.next_move_type,
                        topic_content_id=t.policy.topic_content_id,
                    )
                    t = replace(t, policy=new_policy)
                    used_anchors.add(new_anchor)
            out.append(t)
        return out

    return transform
