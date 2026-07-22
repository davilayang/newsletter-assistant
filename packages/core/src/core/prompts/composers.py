# core/prompts/composers.py
# Pure functions that turn cards / policy state into compact system-message
# blocks the agent appends to ChatContext. No I/O, no LLM. Lives in `core`
# so both the production agent path AND the eval replay substrate import
# the same contract — drift here breaks faithful replay.

import logging

from dataclasses import dataclass

logger = logging.getLogger(__name__)


# ───────────────────────────── Card composers ────────────────────────────────


def compose_profile_card_message(card: dict[str, str]) -> str:
    """Compose the canonical Profile Card as a compact system-message block.

    Caller is expected to gate on `bool(card)` and not call this with an
    empty dict — the function still handles it for safety but the result
    would be a bare "User profile:" header.
    """
    lines = ["User profile:"]
    for attribute, value in card.items():
        lines.append(f"- {attribute}: {value}")
    return "\n".join(lines)


def compose_topic_card_message(card: dict[str, str | list[str]]) -> str:
    """Compose the per-content Topic Card as a compact system-message block.

    Empty card → empty string (caller skips the injection). List-valued
    attributes (e.g. `candidate_tie_backs`) are joined as ` | ` to keep
    the block scannable in the LLM's system message."""
    if not card:
        return ""
    lines = ["Topic card:"]
    for attribute, value in card.items():
        if isinstance(value, list):
            shown = " | ".join(str(v) for v in value)
        else:
            shown = str(value)
        lines.append(f"- {attribute}: {shown}")
    return "\n".join(lines)


# ─────────────────────────── Response policy ─────────────────────────────────


@dataclass(frozen=True)
class ResponsePolicy:
    opening_angle: str  # 'apply' | 'reduce' | 'explain' | 'compare' | 'critique' | 'tie_back'
    hook_anchor: str  # short string from topic or profile; '' when no source
    next_move_type: str  # 'guided_reading' | 'paraphrase_check' | 'drill_down' | 'tie_back'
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
# extractions; it's the safest second-choice anchor. Public — also
# imported by `eval.session_replays.overrides.rotate_anchor` to walk the same
# priority when forcing anchor rotation.
HOOK_ANCHOR_FALLBACKS: tuple[str, ...] = ("core_mechanism", "best_example", "title")


def _extract_hook_anchor(
    topic_card: dict[str, str | list[str]], primary_key: str
) -> str:
    """Pick the best non-empty Topic Card attribute as the hook anchor.

    Tries `primary_key` (the intent-rule's preferred attribute) first.
    `candidate_tie_backs` is special-cased to its first list entry. On
    miss / empty, falls back through `HOOK_ANCHOR_FALLBACKS`. Returns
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
    for fallback_key in HOOK_ANCHOR_FALLBACKS:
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
    explicitly so the LLM doesn't have to re-derive which tool to call.

    `policy.hook_anchor` is intentionally NOT emitted (hotfix 2026-05-29):
    empirical dump-replay showed the same anchor repeated across consecutive
    turns locked the LLM onto one concept ("AI companies must invest heavily...")
    even when user pivoted intent. Anchor still recorded to `policy_log` for
    analytics. Re-enable via select_response_policy + rotation logic when the
    composer-side stateful anchor tracker lands (task #1)."""
    parts = [f"Shape this turn as: {policy.opening_angle}"]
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
