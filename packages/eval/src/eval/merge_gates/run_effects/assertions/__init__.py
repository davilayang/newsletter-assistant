"""Assertion classes for the `run_effects` harness.

Each module exposes `check_<rule>(...)` functions returning an
`AssertionResult`. The runner collects results per-turn and per-session
and asserts at fixture end.
"""

from eval.merge_gates.run_effects.assertions._result import AssertionResult

__all__ = ["AssertionResult"]
