# src/agent/memory/identity.py
# L1 identity strip — Phase 2.1 of the lens-system rebuild.
#
# The strip is a thin always-on identity sentence that goes into the static
# system prompt. It replaces the dead per-turn lens injection that was
# returning the same two facts every turn via the `default` selector path
# (see ai-plannings/2026-05-04_lens-phase2-architecture.md §1).
#
# Cold-start collapse: when no role and no focus are known, the strip
# bootstraps the conversation honestly ("you don't know much yet") instead
# of fabricating a persona stub.

from dataclasses import dataclass

from knowledge.session_store import FactRow


@dataclass(frozen=True)
class Identity:
    """Resolved L1 identity. All fields nullable — cold-start renders a
    different strip when role and focus are both empty."""

    user_name: str | None
    user_role: str | None
    current_focus: str | None


def resolve_identity(
    facts: list[FactRow],
    *,
    user_name: str | None = None,
) -> Identity:
    """Pick the top role + project facts to drive the L1 strip.

    Top fact = highest weight, ties broken by recency (last_used_at then
    created_at). Same ordering rule as `select_facts_for_lens` so the strip
    stays consistent with what the legacy lens path would have surfaced.
    """
    roles = [f for f in facts if f.relation == "role"]
    projects = [f for f in facts if f.relation == "project"]
    return Identity(
        user_name=user_name or None,
        user_role=_top_object(roles),
        current_focus=_top_object(projects),
    )


def build_l1_strip(identity: Identity) -> str:
    """Render the L1 identity strip for substitution into the system prompt.

    Returns the cold-start variant when no role and no focus are known —
    no fabrication of a persona stub from a partial profile.
    """
    if not identity.user_role and not identity.current_focus:
        return (
            "You are a personal thinking partner. You don't know much "
            "about the person yet — ask naturally when context would help."
        )
    parts = [_render_first_sentence(identity)]
    if identity.current_focus:
        parts.append(f"Right now their main focus is {identity.current_focus}.")
    return " ".join(parts)


def _top_object(rows: list[FactRow]) -> str | None:
    if not rows:
        return None

    def _key(f: FactRow) -> tuple[float, float, float]:
        last_used = f.last_used_at.timestamp() if f.last_used_at else float("-inf")
        return (-f.weight, -last_used, -f.created_at.timestamp())

    return sorted(rows, key=_key)[0].object


def _render_first_sentence(identity: Identity) -> str:
    name = identity.user_name
    role = identity.user_role
    if name and role:
        return f"You are a personal thinking partner for {name}. They are a {role}."
    if name:
        return f"You are a personal thinking partner for {name}."
    if role:
        return f"You are a personal thinking partner for someone whose role is {role}."
    return "You are a personal thinking partner."
