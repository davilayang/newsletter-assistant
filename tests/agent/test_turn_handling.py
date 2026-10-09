# tests/agent/test_turn_handling.py
#
# Guards the turn-handling knobs the voice session is built with. These are
# easy to lose silently: LiveKit picks defaults from process launch mode and
# STT capabilities when they are unset, so a regression here changes behaviour
# without changing any test that asserts on transcripts or tools.

from unittest.mock import MagicMock

from agent.agent import build_turn_handling


def test_interruption_is_pinned_to_vad() -> None:
    """Unset, LiveKit enables a hosted ML interruption classifier only in
    dev/console mode or on LiveKit Cloud, and only when the STT streams with
    word-aligned transcripts — so leaving it unset makes local testing and
    production disagree about interruption handling."""
    assert build_turn_handling(MagicMock())["interruption"]["mode"] == "vad"


def test_endpointing_keeps_the_four_second_ceiling() -> None:
    """4.0s covers the dominant 2-3s mid-sentence pause cluster in this user's
    speech; the LiveKit default of 3.0s sat at the edge of it."""
    assert build_turn_handling(MagicMock())["endpointing"]["max_delay"] == 4.0


def test_endpointing_waits_past_a_short_pause_before_committing() -> None:
    """LiveKit's 0.5s default committed a turn after ~1s of silence, splitting
    one spoken thought into several turns (#584)."""
    assert build_turn_handling(MagicMock())["endpointing"]["min_delay"] == 1.2


def test_turn_detection_uses_the_supplied_detector() -> None:
    """The semantic end-of-utterance model must be wired in: without it, VAD
    silence (~0.55s) alone fragments one user thought into several turns."""
    detector = MagicMock()
    assert build_turn_handling(detector)["turn_detection"] is detector
