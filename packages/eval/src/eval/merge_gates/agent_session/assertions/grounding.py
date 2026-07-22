"""Memory + context grounding assertions.

Covers failure modes #4 (degenerate `ask_about_content`) and #6
(sub-agent extraction fallback that completes but returns ungrounded
content). Upgrades the proxy `response_min_length` check on those modes
to explicit grounding checks.

Two checks (substring-based; no LLM judge needed):

- `check_response_cites_sources` — the response must mention at least
  `min_hits` of the expected source phrases (typically the
  `topic_attrs.value` rows for the fetched content). Case-insensitive.
- `check_relevant_to_prior_context` — the response must mention at
  least one `topic_keywords` phrase from the user's question, or
  contain enough substantive content (≥ `_SUBSTANCE_THRESHOLD` chars)
  to plausibly answer it. Catches dodge-style responses
  ("Sure, I'd be happy to help. What else would you like to know?")
  that pass on length alone.
"""

from eval.merge_gates.agent_session.assertions._result import AssertionResult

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


def check_relevant_to_prior_context(
    user_message: str,
    response: str,
    topic_keywords: list[str],
) -> AssertionResult:
    if not topic_keywords:
        return AssertionResult(
            passed=True,
            name="relevant_to_prior_context",
            detail="no topic keywords supplied; assertion noop",
        )
    text = (response or "").lower()
    hits = [k for k in topic_keywords if k.lower() in text]
    if hits:
        return AssertionResult(
            passed=True,
            name="relevant_to_prior_context",
            detail=f"response referenced {len(hits)} prior-context keyword(s): {hits!r}",
        )
    if len(text.strip()) >= _SUBSTANCE_THRESHOLD:
        return AssertionResult(
            passed=True,
            name="relevant_to_prior_context",
            detail=f"response has {len(text.strip())} chars of substance; passing without keyword hit",
        )
    return AssertionResult(
        passed=False,
        name="relevant_to_prior_context",
        detail=(
            f"response did not reference any topic keyword {topic_keywords!r} "
            f"and is too short ({len(text.strip())} chars) to count as substantive"
        ),
    )
