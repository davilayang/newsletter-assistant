"""Unit tests for `eval.merge_gates.agent_session.assertions.turn_shape`."""

from eval.merge_gates.agent_session.assertions.turn_shape import (
    check_no_orphan_placeholder,
)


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


def test_no_unsolicited_recap_red_when_short_ack_then_recap():
    from eval.merge_gates.agent_session.assertions.turn_shape import (
        check_no_unsolicited_recap,
    )

    user_contents = ["okay"]
    assistant_contents = ["You've been exploring Thorsten Ball's core insight that"]
    result = check_no_unsolicited_recap(user_contents, assistant_contents)
    assert result.passed is False
    assert "recap" in result.detail.lower()


def test_no_unsolicited_recap_red_when_short_stop_then_recap():
    from eval.merge_gates.agent_session.assertions.turn_shape import (
        check_no_unsolicited_recap,
    )

    user_contents = ["no, stop"]
    assistant_contents = ["You've been exploring X recently which is interesting"]
    result = check_no_unsolicited_recap(user_contents, assistant_contents)
    assert result.passed is False


def test_no_unsolicited_recap_green_when_substantive_user_question():
    from eval.merge_gates.agent_session.assertions.turn_shape import (
        check_no_unsolicited_recap,
    )

    user_contents = ["Can you walk through what we discussed about X earlier?"]
    assistant_contents = [
        "You've been exploring X — let me recap the three main points"
    ]
    result = check_no_unsolicited_recap(user_contents, assistant_contents)
    assert result.passed is True


def test_no_unsolicited_recap_green_when_no_recap_opener():
    from eval.merge_gates.agent_session.assertions.turn_shape import (
        check_no_unsolicited_recap,
    )

    user_contents = ["okay"]
    assistant_contents = ["Got it. Want me to fetch the next item?"]
    result = check_no_unsolicited_recap(user_contents, assistant_contents)
    assert result.passed is True


def test_no_unsolicited_recap_green_when_no_assistant_turns():
    from eval.merge_gates.agent_session.assertions.turn_shape import (
        check_no_unsolicited_recap,
    )

    result = check_no_unsolicited_recap(["okay"], [])
    assert result.passed is True
