# src/agent/memory/response_policy.py
# Pure mapping from (intent, topic_card, profile_card) → ResponsePolicy.
# No I/O, no LLM. The intent comes from `intent_classifier`; the cards
# come from `knowledge.store.get_topic_card` and
# `knowledge.user_store.get_profile_card`. The policy shapes the
# per-turn injection (opening_angle + hook_anchor) and the agent's
# downstream move (next_move_type).

import logging

from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResponsePolicy:
    opening_angle: str  # 'apply' | 'reduce' | 'explain' | 'compare' | 'critique' | 'tie_back'
    hook_anchor: str  # short string from topic or profile; '' when no source
    next_move_type: str  # 'guided_reading' | 'paraphrase_check' | 'drill_down' | 'tie_back'
    # Active content_id at policy-selection time. When set AND next_move_type
    # is 'drill_down', `compose_policy_message` names the tool + arg
    # explicitly so the LLM doesn't have to re-derive which tool to call
    # (Bug #4 Fallback A — closes the 40% gap left by Phase 1's docstring fix).
    topic_content_id: str | None = None


# (intent → (opening_angle, topic_key, next_move_type))
# `topic_key` is the Topic Card attribute name whose value becomes
# `hook_anchor`. For 'connection' the key is `candidate_tie_backs` and we
# pick the FIRST element (special-cased below).
_RULES: dict[str, tuple[str, str, str]] = {
    "applicability": ("apply", "transferable_pattern", "guided_reading"),
    "focus": ("reduce", "core_mechanism", "drill_down"),
    "mechanism": ("explain", "core_mechanism", "paraphrase_check"),
    "comparison": ("compare", "main_tension", "drill_down"),
    "critique": ("critique", "main_tension", "drill_down"),
    "connection": ("tie_back", "candidate_tie_backs", "tie_back"),
}

_FALLBACK_RULE = _RULES["mechanism"]


# When the rule-keyed attribute is missing/empty but a Topic Card IS
# present, fall back through this list so the policy doesn't degrade
# to a context-free "Shape this turn as: X. Next move: Y." directive.
# `core_mechanism` is the most-populated attribute across real
# extractions; it's the safest second-choice anchor.
_HOOK_ANCHOR_FALLBACKS: tuple[str, ...] = ("core_mechanism", "best_example", "title")


def _extract_hook_anchor(
    topic_card: dict[str, str | list[str]], primary_key: str
) -> str:
    """Pick the best non-empty Topic Card attribute as the hook anchor.

    Tries `primary_key` (the intent-rule's preferred attribute) first.
    `candidate_tie_backs` is special-cased to its first list entry. On
    miss / empty, falls back through `_HOOK_ANCHOR_FALLBACKS`. Returns
    `''` only when every fallback is missing too — i.e. an essentially
    empty Topic Card.
    """

    def _value_for(key: str) -> str:
        raw = topic_card.get(key, "")
        if key == "candidate_tie_backs":
            if isinstance(raw, list) and raw:
                return str(raw[0])
            if raw and not isinstance(raw, list):
                logger.debug(
                    "candidate_tie_backs unexpected type %s; treating as empty",
                    type(raw).__name__,
                )
            return ""
        if isinstance(raw, list):
            return str(raw[0]) if raw else ""
        return str(raw or "")

    primary_value = _value_for(primary_key)
    if primary_value:
        return primary_value
    for fallback_key in _HOOK_ANCHOR_FALLBACKS:
        if fallback_key == primary_key:
            continue
        fallback_value = _value_for(fallback_key)
        if fallback_value:
            return fallback_value
    return ""


def select_response_policy(
    intent: str,
    *,
    topic_card: dict[str, str | list[str]] | None,
    profile_card: dict[str, str] | None,
    topic_content_id: str | None = None,
) -> ResponsePolicy:
    """Map (intent, topic, profile) → ResponsePolicy.

    Empty/missing topic_card → hook_anchor = ''. When a Topic Card is
    present but the rule-keyed attribute is empty, `_extract_hook_anchor`
    falls through to `core_mechanism` → `best_example` → `title` so the
    policy stays informative rather than degrading silently.

    profile_card does not gate selection in v1 (it's an amplifier
    surfaced separately via the Profile Card injection). Unknown intent
    → fall back to 'mechanism' / 'explain' matching the intent
    classifier's own fallback.

    `topic_content_id` is propagated unchanged onto the returned policy so
    `compose_policy_message` can name `ask_about_content` explicitly on
    drill_down turns (Bug #4 Fallback A).
    """
    del profile_card  # ignored here — profile shaping is surfaced separately via the Profile Card injection.
    opening_angle, topic_key, next_move = _RULES.get(intent, _FALLBACK_RULE)

    hook_anchor = _extract_hook_anchor(topic_card, topic_key) if topic_card else ""

    return ResponsePolicy(
        opening_angle=opening_angle,
        hook_anchor=hook_anchor,
        next_move_type=next_move,
        topic_content_id=topic_content_id,
    )


def compose_policy_message(policy: ResponsePolicy) -> str:
    """Compose the per-turn policy note injected as a system message.

    Compact and directive — tells the agent the angle and the next move
    without naming the policy machinery. Exception: on drill_down turns
    where `topic_content_id` is known, name `ask_about_content(content_id=…)`
    explicitly so the LLM doesn't have to re-derive which tool to call."""
    parts = [f"Shape this turn as: {policy.opening_angle}"]
    if policy.hook_anchor:
        parts.append(f"Anchor on: {policy.hook_anchor}")
    if policy.next_move_type == "drill_down" and policy.topic_content_id:
        # Quote the id — real content_ids are URL-shaped (e.g.
        # `medium::https://...`) so an unquoted injection reads ambiguously.
        parts.append(
            f"Next move: drill_down via ask_about_content"
            f'(content_id="{policy.topic_content_id}")'
        )
    else:
        parts.append(f"Next move: {policy.next_move_type}")
    return ". ".join(parts) + "."
