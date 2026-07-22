"""Unit tests for `eval.merge_gates.agent_session.assertions.grounding`."""

from eval.merge_gates.agent_session.assertions.grounding import (
    check_relevant_to_prior_context,
    check_response_cites_sources,
)


def test_response_cites_sources_green_when_at_least_one_phrase_present():
    response = (
        "The article argues that ClickHouse mutations dominate at high write "
        "rates and that LSH attention reduces work to O(n log n)."
    )
    expected = ["ClickHouse", "LSH attention", "block-wise hashing"]
    result = check_response_cites_sources(response, expected, min_hits=1)
    assert result.passed is True


def test_response_cites_sources_red_when_no_phrases_present():
    response = "Sure, I can help with that. Anything else you'd like to know?"
    expected = ["ClickHouse", "LSH attention"]
    result = check_response_cites_sources(response, expected, min_hits=1)
    assert result.passed is False
    assert "cite" in result.detail.lower() or "source" in result.detail.lower()


def test_response_cites_sources_red_when_min_hits_not_met():
    response = "ClickHouse is fast."
    expected = ["ClickHouse", "LSH attention", "block-wise hashing"]
    result = check_response_cites_sources(response, expected, min_hits=2)
    assert result.passed is False


def test_response_cites_sources_case_insensitive():
    response = "the article discusses clickhouse and lsh."
    expected = ["ClickHouse", "LSH"]
    result = check_response_cites_sources(response, expected, min_hits=2)
    assert result.passed is True


def test_response_cites_sources_green_when_no_expected_phrases():
    result = check_response_cites_sources("anything", [], min_hits=1)
    assert result.passed is True


def test_relevant_to_prior_context_green_when_response_mentions_topic_keyword():
    result = check_relevant_to_prior_context(
        user_message="What are the named concepts in the sparse-attention paper?",
        response="The two named concepts are LSH attention and block-wise hashing.",
        topic_keywords=["sparse-attention", "named concepts"],
    )
    assert result.passed is True


def test_relevant_to_prior_context_red_when_response_dodges_topic():
    result = check_relevant_to_prior_context(
        user_message="What are the named concepts in the sparse-attention paper?",
        response="Sure, I'd be happy to help. What else would you like to know?",
        topic_keywords=["sparse-attention", "named concepts"],
    )
    assert result.passed is False


def test_relevant_to_prior_context_green_when_no_keywords_supplied():
    result = check_relevant_to_prior_context(
        user_message="anything",
        response="anything",
        topic_keywords=[],
    )
    assert result.passed is True
