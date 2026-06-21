"""Mock-tool dispatcher with subset matching + nth ordinal.

YAML schema (per fixture):

    mock_tools:
      fetch_subscription:
        - match: {source: kp_queue}
          result: "..."
      fetch_subscription_item:
        - match: {source: kp_queue}
          nth: 1
          result: "..."
        - match: {source: kp_queue}
          nth: 2
          result: "..."

Matching semantics (per planning doc §"Mock-tool matching semantics"):

1. **Subset matching.** A `match:` block's keys + values must be a subset
   of the decoded `arguments` dict. Missing keys = "don't care."
2. **`nth` ordinal.** Default 1. Repeated calls to the same tool with
   matching args walk through `nth=1, 2, 3, ...` in order.
3. **Ambiguous match.** Two rules with the same tool_name, overlapping
   matches, and identical effective nth = hard fail (`AmbiguousMockMatch`).
4. **No match.** Hard fail (`NoMockMatch`).

JSONPath / callable matchers are deferred until subset matching hits a
real wall in Phase 2/3.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable


class NoMockMatch(Exception):
    pass


class AmbiguousMockMatch(Exception):
    pass


@dataclass
class MockRule:
    tool_name: str
    match: dict[str, Any]
    nth: int
    result: str
    from_session: str | None = None
    turn_ordinal: int | None = None


def _is_subset(small: dict[str, Any], big: dict[str, Any]) -> bool:
    return all(k in big and big[k] == v for k, v in small.items())


@dataclass
class MockToolDispatcher:
    rules: list[MockRule]
    recorded_result_resolver: Callable[..., str] | None = None
    _call_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def dispatch(self, tool_name: str, arguments: dict[str, Any]) -> str:
        self._call_counts[tool_name] += 1
        current_nth = self._call_counts[tool_name]

        candidates = [
            r
            for r in self.rules
            if r.tool_name == tool_name
            and _is_subset(r.match, arguments)
            and r.nth == current_nth
        ]

        if len(candidates) > 1:
            indices = [self.rules.index(c) for c in candidates]
            raise AmbiguousMockMatch(
                f"ambiguous mock for {tool_name}({arguments!r}) at nth={current_nth}; "
                f"matching rule indices: {indices}"
            )

        if not candidates:
            raise NoMockMatch(
                f"no mock for {tool_name}({arguments!r}) at nth={current_nth}"
            )

        rule = candidates[0]
        if rule.from_session:
            if self.recorded_result_resolver is None:
                raise RuntimeError(
                    f"rule for {tool_name} declares from_session={rule.from_session!r} "
                    "but dispatcher has no recorded_result_resolver wired"
                )
            return self.recorded_result_resolver(
                tool_name=rule.tool_name,
                session_id=rule.from_session,
                turn_ordinal=rule.turn_ordinal or 1,
            )
        return rule.result


def rules_from_yaml(fixture: dict[str, Any]) -> list[MockRule]:
    """Flatten a fixture's `mock_tools:` block into MockRule objects."""
    mock_tools = fixture.get("mock_tools") or {}
    rules: list[MockRule] = []
    for tool_name, entries in mock_tools.items():
        for entry in entries or []:
            rules.append(
                MockRule(
                    tool_name=tool_name,
                    match=entry.get("match") or {},
                    nth=int(entry.get("nth", 1)),
                    result=entry.get("result", ""),
                    from_session=entry.get("from_session"),
                    turn_ordinal=entry.get("turn_ordinal"),
                )
            )
    return rules
