# eval/replay/overrides.py
# Composable transforms over a list of ReplayTurns. Each override is a
# `list[ReplayTurn] -> list[ReplayTurn]` function; `run_ab` applies them
# in order before assembling messages. Cross-turn awareness (e.g.,
# rotate-when-same-anchor-repeats-N×) is why overrides act on the whole
# list, not turn-by-turn.

from collections.abc import Callable
from dataclasses import replace

from core.prompts.composers import (
    _HOOK_ANCHOR_FALLBACKS,
    ResponsePolicy,
    select_response_policy,
)

from .session import ReplayTurn

TurnOverride = Callable[[list[ReplayTurn]], list[ReplayTurn]]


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

    Walks `_HOOK_ANCHOR_FALLBACKS` (core_mechanism → best_example →
    title) and returns the first value not in `used_anchors`. Returns
    the current anchor unchanged if every fallback is empty or already
    used — better to repeat than to emit a blank.
    """
    for key in _HOOK_ANCHOR_FALLBACKS:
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
        run_anchor: str | None = None
        run_count = 0
        used_anchors: set[str] = set()
        current_cid: str | None = None
        for t in turns:
            # Reset rotation state when the active content changes —
            # lock-in is per-content, not per-session.
            if t.topic_content_id != current_cid:
                current_cid = t.topic_content_id
                run_anchor = None
                run_count = 0
                used_anchors = set()

            anchor = t.policy.hook_anchor
            if anchor and anchor == run_anchor:
                run_count += 1
            else:
                run_anchor = anchor
                run_count = 1

            if anchor:
                used_anchors.add(anchor)

            if run_count > max_consecutive and t.topic_card:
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
                    run_anchor = new_anchor
                    run_count = 1
            out.append(t)
        return out

    return transform
