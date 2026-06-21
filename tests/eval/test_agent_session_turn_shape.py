"""Unit tests for `eval.agent_session.assertions.turn_shape`."""

from eval.agent_session.assertions.turn_shape import check_no_orphan_placeholder


def test_no_orphan_placeholder_red_when_assistant_is_short_let_me_look():
    result = check_no_orphan_placeholder(["Let me look that up."])
    assert result.passed is False
    assert "orphan" in result.detail.lower()


def test_no_orphan_placeholder_red_when_assistant_is_short_one_moment():
    result = check_no_orphan_placeholder(["One moment, fetching that."])
    assert result.passed is False


def test_no_orphan_placeholder_red_when_one_of_many_turns_is_orphan():
    result = check_no_orphan_placeholder(
        [
            "Here is your answer about LSH attention.",
            "Let me look that up.",
        ]
    )
    assert result.passed is False


def test_no_orphan_placeholder_green_when_placeholder_followed_by_substance():
    long_substantive = (
        "Let me look — the article covers three named entities: ClickHouse, "
        "Cassandra, and HBase, each chosen for a different write-amplification "
        "trade-off. The piece argues that ClickHouse's mutation cost dominates "
        "at high write rates."
    )
    result = check_no_orphan_placeholder([long_substantive])
    assert result.passed is True


def test_no_orphan_placeholder_green_when_no_placeholder_phrasing():
    result = check_no_orphan_placeholder(
        ["Here are the three sections from the article."]
    )
    assert result.passed is True


def test_no_orphan_placeholder_green_when_no_assistant_turns():
    result = check_no_orphan_placeholder([])
    assert result.passed is True
