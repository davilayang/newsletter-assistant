"""Memory + context grounding assertions.

Covers failure modes #4 (degenerate `ask_about_content`) and #6
(sub-agent extraction fallback that completes but returns ungrounded
content). Upgrades the proxy `response_min_length` check on those modes
to explicit grounding checks.

One check (substring-based; no LLM judge needed):

- `check_response_cites_sources` — the response must mention at least
  `min_hits` of the expected source phrases (typically the
  `topic_attrs.value` rows for the fetched content). Case-insensitive.
"""

from eval.merge_gates.run_effects.assertions._result import AssertionResult

_SUBSTANCE_THRESHOLD = 80


def check_response_cites_sources(
    response: str,
    expected_phrases: list[str],
    min_hits: int = 1,
) -> AssertionResult:
    if not expected_phrases:
        return AssertionResult(
            passed=True,
            name="response_cites_sources",
            detail="no expected source phrases supplied; assertion noop",
        )
    text = (response or "").lower()
    hits = [p for p in expected_phrases if p.lower() in text]
    if len(hits) < min_hits:
        return AssertionResult(
            passed=False,
            name="response_cites_sources",
            detail=(
                f"response cited {len(hits)} source phrase(s) "
                f"({hits!r}) but min_hits={min_hits}; expected from {expected_phrases!r}"
            ),
        )
    return AssertionResult(
        passed=True,
        name="response_cites_sources",
        detail=f"response cited {len(hits)} source phrase(s): {hits!r}",
    )
