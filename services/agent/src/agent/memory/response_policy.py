# src/agent/memory/response_policy.py
# Pure mapping from (intent, topic_card, profile_card) → ResponsePolicy.
# No I/O, no LLM. The intent comes from `intent_classifier`; the cards
# come from `knowledge.store.get_topic_card` and
# `knowledge.session_store.get_profile_card`. The policy shapes the
# per-turn injection (opening_angle + hook_anchor) and the agent's
# downstream move (next_move_type).

from dataclasses import dataclass


@dataclass(frozen=True)
class ResponsePolicy:
    opening_angle: str  # 'apply' | 'reduce' | 'explain' | 'compare' | 'critique' | 'tie_back'
    hook_anchor: str  # short string from topic or profile; '' when no source
    next_move_type: str  # 'guided_reading' | 'paraphrase_check' | 'drill_down' | 'tie_back'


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


def select_response_policy(
    intent: str,
    *,
    topic_card: dict[str, str | list[str]] | None,
    profile_card: dict[str, str] | None,
) -> ResponsePolicy:
    """Map (intent, topic, profile) → ResponsePolicy.

    Empty/missing topic_card → hook_anchor = ''. profile_card does not gate
    selection in v1 (it's an amplifier surfaced separately via the Profile
    Card injection). Unknown intent → fall back to 'mechanism' / 'explain'
    matching the intent classifier's own fallback.
    """
    del profile_card  # reserved for v2 — see plan §"Open questions"
    opening_angle, topic_key, next_move = _RULES.get(intent, _FALLBACK_RULE)

    hook_anchor = ""
    if topic_card:
        raw = topic_card.get(topic_key, "")
        if topic_key == "candidate_tie_backs":
            if isinstance(raw, list) and raw:
                hook_anchor = str(raw[0])
        else:
            hook_anchor = str(raw or "")

    return ResponsePolicy(
        opening_angle=opening_angle,
        hook_anchor=hook_anchor,
        next_move_type=next_move,
    )


def compose_policy_message(policy: ResponsePolicy) -> str:
    """Compose the per-turn policy note injected as a system message.

    Compact and directive — tells the agent the angle and the next move
    without naming the policy machinery."""
    parts = [f"Shape this turn as: {policy.opening_angle}"]
    if policy.hook_anchor:
        parts.append(f"Anchor on: {policy.hook_anchor}")
    parts.append(f"Next move: {policy.next_move_type}")
    return ". ".join(parts) + "."
