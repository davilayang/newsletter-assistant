# tests/agent/memory/test_skip_lens.py
# Unit tests for _should_skip_lens — the closer/interrupter gate in inject_per_turn.


import pytest


@pytest.mark.parametrize(
    "text, expected",
    [
        # Should skip — empty / blank
        ("", True),
        ("   ", True),
        # Should skip — bare closers
        ("stop", True),
        ("okay", True),
        ("ok", True),
        # Should skip — closer with trailing punctuation / filler
        ("Okay, stop.", True),
        ("Yes.", True),
        ("Sure!", True),
        ("Thanks!", True),
        # Should skip — short non-question (<3 words, no ?)
        ("Got it", True),
        ("No thanks", True),
        # Should NOT skip — contains a question mark
        ("Tell me more about GPT-5.5?", False),
        ("What's new in The Batch?", False),
        # Should NOT skip — substantive utterance (3+ words, no closer prefix)
        ("Summarise the article on dbt incremental models.", False),
        ("What did the author say about warehouse costs?", False),
        ("Tell me more about this.", False),
    ],
)
def test_should_skip_lens(text: str, expected: bool) -> None:
    from agent.memory.context import _should_skip_lens

    assert _should_skip_lens(text) is expected
