# tests/agent/test_help.py


def test_load_help_returns_message_and_triggers() -> None:
    from agent.help import load_help

    msg, triggers = load_help()
    assert "go broad" in msg.lower()
    assert "/help" in triggers


def test_is_help_request_explicit_slash() -> None:
    from agent.help import is_help_request

    assert is_help_request("/help") is True


def test_is_help_request_phrase() -> None:
    from agent.help import is_help_request

    assert is_help_request("what can you do") is True
    assert is_help_request("remind me how to use this") is True
    assert is_help_request("how do i use this") is True


def test_is_help_request_negative() -> None:
    from agent.help import is_help_request

    assert is_help_request("summarise this article") is False
    assert is_help_request("read me the medium digest") is False
    assert is_help_request("") is False
    # 'help me out' is NOT a trigger — generic help requests should reach the LLM
    assert is_help_request("can you help me out fetching this article") is False


def test_is_help_request_case_insensitive() -> None:
    from agent.help import is_help_request

    assert is_help_request("WHAT CAN YOU DO") is True
    assert is_help_request("/HELP") is True
