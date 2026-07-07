"""Tests for the apply-coaching bypass (explicit "help me apply this/it").

Design provenance (evals on 13 real prod sessions, 2026-07-06):
- Implicit tool routing on natural apply-asks is dead: 2-7% fire-rate,
  name/prompt-invariant, because the answer already sits in ChatContext.
- Explicit invocation phrasing fires 88% via model routing — but an
  advertised capability must be deterministic, so a strict whitelist
  matcher is the PRIMARY trigger (same say + StopResponse pattern as
  /help and /stop).
- Matcher is a strict literal PREFIX whitelist, never a regex: a loose
  "apply + my project" pattern would re-trigger on the user's grounding
  reply ("mostly the retrieval part of my project") and loop.
- Turn 2 needs no state: with the grounding question in chat history the
  main agent tied the answer to the user's named target 29/29 in replay.
"""

import pytest

# ── is_apply_coaching_request ────────────────────────────────────────────────


def test_canonical_phrase_matches():
    from agent.apply_coach import is_apply_coaching_request

    assert is_apply_coaching_request("help me apply this") is True


def test_prefix_with_continuation_matches():
    from agent.apply_coach import is_apply_coaching_request

    assert is_apply_coaching_request("help me apply this to my knowledge os") is True
    assert is_apply_coaching_request("help me apply it to our data pipeline") is True


def test_case_and_whitespace_insensitive():
    from agent.apply_coach import is_apply_coaching_request

    assert is_apply_coaching_request("Help me apply this.") is True
    assert is_apply_coaching_request("  HELP ME APPLY IT  ") is True


def test_rejects_grounding_reply_shapes():
    """Loop safety: the user's turn-2 grounding reply must NEVER re-trigger."""
    from agent.apply_coach import is_apply_coaching_request

    assert is_apply_coaching_request("mostly the retrieval part of my project") is False
    assert is_apply_coaching_request("i think flexible goal-setting is key") is False
    assert is_apply_coaching_request("apply this to my knowledge os") is False


def test_rejects_mid_sentence_and_near_phrases():
    """Strict prefix whitelist — no regex, no mid-sentence match."""
    from agent.apply_coach import is_apply_coaching_request

    assert is_apply_coaching_request("can you help me apply this") is False
    assert is_apply_coaching_request("what's applicable to my knowledge os?") is False
    assert is_apply_coaching_request("please help me apply this") is False


def test_rejects_empty_and_whitespace():
    from agent.apply_coach import is_apply_coaching_request

    assert is_apply_coaching_request("") is False
    assert is_apply_coaching_request("   ") is False


# ── elicit_grounding_question ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_no_active_content_returns_guard_message(monkeypatch):
    """Phrase spoken with nothing fetched → graceful guard, no LLM call."""
    import agent.apply_coach as ac

    monkeypatch.setattr(ac, "get_active_content_id", lambda session_id: None)

    called = False

    async def fake_call(*a, **kw):
        nonlocal called
        called = True

    monkeypatch.setattr(ac, "llm_call", fake_call)

    result = await ac.elicit_grounding_question("help me apply this", session_id="s1")

    assert result == ac.NO_CONTENT_MESSAGE
    assert called is False


@pytest.mark.asyncio
async def test_returns_subagent_question_grounded_in_cards(monkeypatch):
    """Success path: subagent gets the ask + Profile + Topic card (it must
    load both itself — bypasses run before per-turn card injection) and its
    question is returned verbatim."""
    from types import SimpleNamespace

    import agent.apply_coach as ac

    monkeypatch.setattr(ac, "get_active_content_id", lambda session_id: "c1")
    monkeypatch.setattr(
        ac, "load_profile_card", lambda: {"project": "Personal Knowledge OS"}
    )
    monkeypatch.setattr(
        ac,
        "load_topic_card",
        lambda content_id: {"core_mechanism": "iterative verifier loop"},
    )

    seen = {}

    async def fake_call(content, instruction, **kw):
        seen["content"] = content
        return SimpleNamespace(text="Which part — retrieval, or wiki synthesis?")

    monkeypatch.setattr(ac, "llm_call", fake_call)

    result = await ac.elicit_grounding_question(
        "help me apply this to my knowledge os", session_id="s1"
    )

    assert result == "Which part — retrieval, or wiki synthesis?"
    assert "Personal Knowledge OS" in seen["content"]
    assert "iterative verifier loop" in seen["content"]
    assert "help me apply this to my knowledge os" in seen["content"]


@pytest.mark.asyncio
async def test_llm_failure_falls_back_to_canned_question(monkeypatch):
    """All backends down → generic grounding question, never a dead-air bypass."""
    import agent.apply_coach as ac

    monkeypatch.setattr(ac, "get_active_content_id", lambda session_id: "c1")
    monkeypatch.setattr(ac, "load_profile_card", lambda: {})
    monkeypatch.setattr(ac, "load_topic_card", lambda content_id: {})

    async def fake_call(*a, **kw):
        raise RuntimeError("all backends failed")

    monkeypatch.setattr(ac, "llm_call", fake_call)

    result = await ac.elicit_grounding_question("help me apply this", session_id="s1")

    assert result == ac.FALLBACK_QUESTION


# ── _try_apply_coach_bypass integration shape ────────────────────────────────


@pytest.mark.asyncio
async def test_try_apply_coach_bypass_fires_and_speaks_question(monkeypatch):
    """On match: speaks the elicited grounding question + returns True.
    say() must append to chat history (default) — turn 2 depends on it."""
    from unittest.mock import AsyncMock, MagicMock

    import agent.apply_coach as ac

    from agent.agent import _try_apply_coach_bypass

    async def fake_elicit(user_text, session_id):
        return "Which part — retrieval, or wiki synthesis?"

    monkeypatch.setattr(ac, "elicit_grounding_question", fake_elicit)

    sess = MagicMock()
    sess.say = AsyncMock()

    fired = await _try_apply_coach_bypass(
        sess, "help me apply this", source="voice", session_id="s1"
    )

    assert fired is True
    sess.say.assert_awaited_once_with("Which part — retrieval, or wiki synthesis?")


@pytest.mark.asyncio
async def test_try_apply_coach_bypass_skips_normal_turn():
    from unittest.mock import AsyncMock, MagicMock

    from agent.agent import _try_apply_coach_bypass

    sess = MagicMock()
    sess.say = AsyncMock()

    fired = await _try_apply_coach_bypass(
        sess, "what's applicable to my knowledge os?", source="voice", session_id="s1"
    )

    assert fired is False
    sess.say.assert_not_called()


@pytest.mark.asyncio
async def test_card_loading_failure_falls_back(monkeypatch):
    """Card load/serialization raising must not dead-air the bypass."""
    import agent.apply_coach as ac

    monkeypatch.setattr(ac, "get_active_content_id", lambda session_id: "c1")

    def boom():
        raise KeyError("partially-populated card")

    monkeypatch.setattr(ac, "load_profile_card", boom)

    result = await ac.elicit_grounding_question("help me apply this", session_id="s1")

    assert result == ac.FALLBACK_QUESTION


@pytest.mark.asyncio
async def test_blank_subagent_output_falls_back(monkeypatch):
    """Blank/whitespace subagent output must never reach session.say('')."""
    from types import SimpleNamespace

    import agent.apply_coach as ac

    monkeypatch.setattr(ac, "get_active_content_id", lambda session_id: "c1")
    monkeypatch.setattr(ac, "load_profile_card", lambda: {})
    monkeypatch.setattr(ac, "load_topic_card", lambda content_id: {})

    async def fake_call(*a, **kw):
        return SimpleNamespace(text="   \n")

    monkeypatch.setattr(ac, "llm_call", fake_call)

    result = await ac.elicit_grounding_question("help me apply this", session_id="s1")

    assert result == ac.FALLBACK_QUESTION


@pytest.mark.asyncio
async def test_prompt_label_read_from_settings(monkeypatch):
    """Label comes from Settings.coaching_apply_prompt_label (family
    convention: every family label is env-selectable). A bogus label makes
    get_prompt raise, which the fallback path absorbs."""
    import agent.apply_coach as ac

    from core.config import settings

    monkeypatch.setattr(ac, "get_active_content_id", lambda session_id: "c1")
    monkeypatch.setattr(ac, "load_profile_card", lambda: {})
    monkeypatch.setattr(ac, "load_topic_card", lambda content_id: {})

    async def fake_call(*a, **kw):
        raise AssertionError("llm_call must not be reached with a bogus label")

    monkeypatch.setattr(ac, "llm_call", fake_call)
    monkeypatch.setattr(
        settings, "coaching_apply_prompt_label", "does_not_exist", raising=False
    )

    result = await ac.elicit_grounding_question("help me apply this", session_id="s1")

    assert result == ac.FALLBACK_QUESTION
