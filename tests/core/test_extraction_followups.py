# Unit tests for core.extraction_followups — verifies that
# `parse_followup_questions` survives the formatting variations the v3
# prompt actually produces.

from core.extraction_followups import parse_followup_questions

_EXTRACTION_NUMBERED = """\
Core idea: RAG pipelines benefit from query rewriting.
What's new or non-obvious: Most enterprise teams skip multi-query retrieval.
Named concepts and entities: Andrej Karpathy, RAG, multi-query retrieval
Likely follow-up questions:
1. How does multi-query retrieval handle latency at scale?
2. What's the tradeoff between query rewriting and fine-tuning?
3. Why does Andrej think agentic search wins?
4. Which datasets did they benchmark on?
Mechanism, method, or approach: The retriever runs k variants per query.
Notable quotes: Andrej: "we should embed the question, not the answer."
"""

_EXTRACTION_BULLETED = """\
Core idea: Voice agents should think out loud.
Likely follow-up questions:
- How long can a thinking pause be before users disengage?
- What signals make a pause feel intentional?
- Why is silent latency worse than acknowledged latency?
Mechanism, method, or approach: Verbal acknowledgment within 1–2s.
"""

_EXTRACTION_BARE = """\
Likely follow-up questions:
How does RAG handle latency at scale?
What's the tradeoff vs fine-tuning?
"""

_EXTRACTION_INLINE_FIRST = """\
Core idea: x.
Likely follow-up questions: How does X work?
2. Why does Y matter?
Notable quotes: "x"
"""

_EXTRACTION_NO_SECTION = """\
Core idea: x.
What's new or non-obvious: y.
"""


def test_parses_numbered_list() -> None:
    qs = parse_followup_questions(_EXTRACTION_NUMBERED)
    assert qs == [
        "How does multi-query retrieval handle latency at scale?",
        "What's the tradeoff between query rewriting and fine-tuning?",
        "Why does Andrej think agentic search wins?",
        "Which datasets did they benchmark on?",
    ]


def test_parses_bulleted_list() -> None:
    qs = parse_followup_questions(_EXTRACTION_BULLETED)
    assert qs == [
        "How long can a thinking pause be before users disengage?",
        "What signals make a pause feel intentional?",
        "Why is silent latency worse than acknowledged latency?",
    ]


def test_parses_bare_lines() -> None:
    assert parse_followup_questions(_EXTRACTION_BARE) == [
        "How does RAG handle latency at scale?",
        "What's the tradeoff vs fine-tuning?",
    ]


def test_parses_question_on_header_line() -> None:
    qs = parse_followup_questions(_EXTRACTION_INLINE_FIRST)
    assert qs == ["How does X work?", "Why does Y matter?"]


def test_returns_empty_when_section_absent() -> None:
    assert parse_followup_questions(_EXTRACTION_NO_SECTION) == []


def test_returns_empty_for_empty_input() -> None:
    assert parse_followup_questions("") == []
    assert parse_followup_questions("   \n  \n") == []


def test_stops_at_next_section_header_case_insensitive() -> None:
    text = "Likely follow-up questions:\n1. Q?\nNOTABLE QUOTES: stuff\n2. Q2?\n"
    # NOTABLE QUOTES is a known section header (case-insensitive); the
    # second numbered line is outside the follow-up section.
    assert parse_followup_questions(text) == ["Q?"]


def test_ignores_blank_lines_within_section() -> None:
    text = "Likely follow-up questions:\n\n1. A?\n\n2. B?\nMechanism, method, or approach: x"
    assert parse_followup_questions(text) == ["A?", "B?"]
