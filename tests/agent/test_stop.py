"""Tests for stop-bypass (mirror of test_help.py for the /help bypass).

Production session newsletter-16483caad3f8 turn 6432 (2026-05-28):
user typed "stop", agent acknowledged then continued speaking the
locked-in thesis. Reproduced 2026-05-29 in replay (test1_hotfix_replay)
turn 2 even after the 0.28.2 anchor-strip hotfix.

The fix mirrors /help: deterministic intercept BEFORE the LLM, short
ack via session.say(), caller raises StopResponse() (voice) or returns
early (text) — never reaches generate_reply.

Trigger discipline (avoid false positives like "I want to stop using
this feature"):
- Whitelist of short phrases ONLY (substring match REJECTED)
- ≤3-word cap on the user turn
- Past-tense ("stopped") not in whitelist → rejected
"""

import pytest

# ── is_stop_request ─────────────────────────────────────────────────────────


def test_simple_stop_matches():
    from agent.stop import is_stop_request

    assert is_stop_request("stop") is True


def test_stop_with_trailing_punctuation():
    from agent.stop import is_stop_request

    assert is_stop_request("stop.") is True
    assert is_stop_request("stop!") is True
    assert is_stop_request("stop?") is True


def test_stop_uppercase():
    from agent.stop import is_stop_request

    assert is_stop_request("STOP") is True
    assert is_stop_request("Stop") is True


def test_short_polite_variants_match():
    from agent.stop import is_stop_request

    for phrase in ("pause", "wait", "halt", "shh", "quiet"):
        assert is_stop_request(phrase) is True, f"{phrase!r} should trigger"


def test_two_and_three_word_whitelist_phrases_match():
    from agent.stop import is_stop_request

    for phrase in (
        "hold on",
        "be quiet",
        "stop talking",
        "stop please",
        "stop now",
        "one moment",
    ):
        assert is_stop_request(phrase) is True, f"{phrase!r} should trigger"


def test_rejects_long_phrase_containing_stop():
    """≤3-word cap kills substring false positives."""
    from agent.stop import is_stop_request

    assert is_stop_request("I want to stop using this feature") is False
    assert is_stop_request("what should I stop doing now") is False
    assert is_stop_request("we should stop and think about this") is False


def test_rejects_unlisted_short_phrase():
    """Even a 2-3 word phrase containing 'stop' rejected if not in whitelist."""
    from agent.stop import is_stop_request

    assert is_stop_request("stop the music") is False  # 3 words, not in whitelist
    assert is_stop_request("stop everything") is False


def test_rejects_past_tense():
    """'stopped' / 'paused' aren't commands."""
    from agent.stop import is_stop_request

    assert is_stop_request("stopped") is False
    assert is_stop_request("paused") is False
    assert is_stop_request("waited") is False


def test_rejects_empty_and_whitespace():
    from agent.stop import is_stop_request

    assert is_stop_request("") is False
    assert is_stop_request("   ") is False
    assert is_stop_request("\n") is False


def test_rejects_question_about_stopping():
    """Question shape ≠ command shape."""
    from agent.stop import is_stop_request

    assert is_stop_request("can you stop?") is False  # 3 words but not in whitelist


# ── load_stop ────────────────────────────────────────────────────────────────


def test_load_stop_returns_tuple_of_ack_and_triggers():
    from agent.stop import load_stop

    ack, triggers = load_stop()
    assert isinstance(ack, str) and ack, "ack must be non-empty"
    assert isinstance(triggers, tuple) and triggers, "triggers must be non-empty"
    assert "stop" in triggers, "'stop' must be in the trigger whitelist"


def test_load_stop_is_cached():
    """Cached via lru_cache — repeat calls return the same tuple object."""
    from agent.stop import load_stop

    first = load_stop()
    second = load_stop()
    assert first is second, "load_stop must be lru_cached"


# ── _try_stop_bypass integration shape ───────────────────────────────────────


@pytest.mark.asyncio
async def test_try_stop_bypass_fires_for_stop_text():
    """On match: interrupts current speech + says ack + returns True."""
    from unittest.mock import AsyncMock, MagicMock

    from agent.agent import _try_stop_bypass

    sess = MagicMock()
    sess.interrupt = AsyncMock()
    sess.say = AsyncMock()

    fired = await _try_stop_bypass(sess, "stop", source="text")

    assert fired is True
    sess.interrupt.assert_awaited_once()
    sess.say.assert_awaited_once()


@pytest.mark.asyncio
async def test_try_stop_bypass_skips_for_normal_turn():
    """No match: returns False, does NOT interrupt or say anything."""
    from unittest.mock import AsyncMock, MagicMock

    from agent.agent import _try_stop_bypass

    sess = MagicMock()
    sess.interrupt = AsyncMock()
    sess.say = AsyncMock()

    fired = await _try_stop_bypass(
        sess, "what does the speaker think about that?", source="text"
    )

    assert fired is False
    sess.interrupt.assert_not_called()
    sess.say.assert_not_called()


@pytest.mark.asyncio
async def test_try_stop_bypass_tolerates_interrupt_runtime_error():
    """When nothing in progress to interrupt, sess.interrupt() raises RuntimeError.
    Bypass must catch that and continue (matches help-bypass tolerance)."""
    from unittest.mock import AsyncMock, MagicMock

    from agent.agent import _try_stop_bypass

    sess = MagicMock()
    sess.interrupt = AsyncMock(side_effect=RuntimeError("nothing to interrupt"))
    sess.say = AsyncMock()

    fired = await _try_stop_bypass(sess, "stop", source="voice")

    assert fired is True
    sess.say.assert_awaited_once()  # ack still emitted
