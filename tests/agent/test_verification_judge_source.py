"""The runtime session scorer's judge is declared in config, not hard-coded.

`core.verification` grades live sessions. Its judge was a module constant, so
"what judges the session scores?" had a different answer from every other
surface, and nothing compared it against the model being graded.

Asserting the constant equals the config value would pass trivially while both
happen to read "claude-sonnet-5" — so this changes the declaration and asserts
the resolved judge follows it.
"""

import asyncio

import pytest


def test_runtime_judge_follows_the_declaration(monkeypatch):
    import core.judges as judges

    from core.verification import resolve_runtime_judge

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(
        judges,
        "load_models",
        lambda: {
            "primary": {"model": "gpt-5.6-luna"},
            "judges": {
                "session_scores": {"model": "claude-haiku-4-5", "provider": "anthropic"}
            },
        },
    )
    assert resolve_runtime_judge() == "claude-haiku-4-5"


def test_runtime_judge_refuses_to_grade_its_own_output(monkeypatch):
    import core.judges as judges

    from core.verification import resolve_runtime_judge

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(
        judges,
        "load_models",
        lambda: {
            "primary": {"model": "gpt-5.6-luna"},
            "judges": {
                "session_scores": {"model": "gpt-5.6-luna", "provider": "openai"}
            },
        },
    )
    with pytest.raises(ValueError, match="grade its own"):
        resolve_runtime_judge()


def test_explicit_model_is_still_guarded(monkeypatch):
    """calibrate.py passes model= directly, so an explicit argument that names
    the subject would otherwise self-grade with the registry none the wiser."""
    import core.judges as judges

    from core.verification import judge_statement

    monkeypatch.setattr(
        judges, "load_models", lambda: {"primary": {"model": "gpt-5.6-luna"}}
    )
    with pytest.raises(ValueError, match="grade its own"):
        asyncio.run(judge_statement("packet", model="gpt-5.6-luna"))


def test_non_anthropic_runtime_judge_is_refused_not_mis_dispatched(monkeypatch):
    """verification builds ChatAnthropic. A declared openai judge resolves fine
    but would be sent through the wrong SDK — say so instead."""
    import core.judges as judges

    from core.verification import judge_statement

    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(
        judges,
        "load_models",
        lambda: {
            "primary": {"model": "x"},
            "judges": {"session_scores": {"model": "gpt-4.1", "provider": "openai"}},
        },
    )
    with pytest.raises(ValueError, match="Anthropic"):
        asyncio.run(judge_statement("packet"))
