# src/knowledge/briefs/state_machine.py
# Pure-function brief lifecycle transition validator.
#
# Per ai-plannings/2026-06-10_mcp-exit-ramp-substrate.md §2.2, brief lifecycle
# is enforced at the application layer — there is no DB CHECK constraint or
# trigger. The absence of any write path that mutates a terminal-state brief
# is what locks it (same model as body immutability).

TERMINAL_STATES: frozenset[str] = frozenset({"executed", "abandoned", "superseded"})

_ALLOWED: dict[str, frozenset[str]] = {
    "published": frozenset({"claimed", "abandoned", "superseded"}),
    "claimed": frozenset({"executed", "abandoned"}),
    "executed": frozenset(),
    "abandoned": frozenset(),
    "superseded": frozenset(),
}


class InvalidTransitionError(ValueError):
    """Raised when an attempted brief status transition is not allowed."""


def validate_transition(current: str, target: str) -> None:
    """Raise InvalidTransitionError if `current` → `target` is not allowed.

    The allowed graph:
        published → claimed | abandoned | superseded
        claimed   → executed | abandoned
        executed / abandoned / superseded are terminal.
    """
    allowed = _ALLOWED.get(current)
    if allowed is None:
        raise InvalidTransitionError(f"unknown current status: {current!r}")
    if target not in allowed:
        raise InvalidTransitionError(f"cannot transition {current!r} → {target!r}")
