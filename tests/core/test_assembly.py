# tests/core/test_assembly.py

from datetime import datetime, timezone

from core.prompts.assembly import (
    PriorSummary,
    assemble_full_context,
    build_session_prefix,
    compose_lens_path_messages,
    compose_per_turn_block_canonical,
    compose_policy_injection,
)
from core.prompts.composers import ResponsePolicy

_TOPIC = {
    "title": "Article X",
    "core_mechanism": "the X mechanism",
    "best_example": "best ex",
}
_PROFILE = {"role": "engineer", "curiosity": "agent workflows"}
_POLICY = ResponsePolicy(
    opening_angle="explain",
    hook_anchor="the X mechanism",
    next_move_type="paraphrase_check",
    topic_content_id=None,
)
_DRILL_POLICY = ResponsePolicy(
    opening_angle="reduce",
    hook_anchor="the X mechanism",
    next_move_type="drill_down",
    topic_content_id="medium::https://example.com/x",
)


# ─────────────────────────── build_session_prefix ────────────────────────────


def test_build_session_prefix_no_summaries_returns_timestamp_only() -> None:
    ts = datetime(2026, 5, 29, 10, 30, tzinfo=timezone.utc)
    out = build_session_prefix([], ts)

    assert len(out) == 1
    assert out[0]["role"] == "assistant"
    assert out[0]["content"].startswith("Current date and time: ")
    assert "Friday, May 29, 2026" in out[0]["content"]


def test_build_session_prefix_with_one_summary() -> None:
    ts = datetime(2026, 5, 29, 10, 30, tzinfo=timezone.utc)
    summaries = [
        PriorSummary(
            started_at=datetime(2026, 5, 28, 9, 0, tzinfo=timezone.utc),
            summary="discussed X",
        ),
    ]
    out = build_session_prefix(summaries, ts)

    assert len(out) == 2
    assert out[0]["role"] == "assistant"
    assert out[0]["content"].startswith("Previous conversation session summaries:")
    assert "[2026-05-28 09:00] discussed X" in out[0]["content"]
    assert out[1]["content"].startswith("Current date and time: ")


def test_build_session_prefix_three_summaries_preserves_order() -> None:
    ts = datetime(2026, 5, 29, 10, 30, tzinfo=timezone.utc)
    summaries = [
        PriorSummary(datetime(2026, 5, 28, 9, 0, tzinfo=timezone.utc), "first"),
        PriorSummary(datetime(2026, 5, 27, 9, 0, tzinfo=timezone.utc), "second"),
        PriorSummary(datetime(2026, 5, 26, 9, 0, tzinfo=timezone.utc), "third"),
    ]
    out = build_session_prefix(summaries, ts)

    body = out[0]["content"]
    assert body.index("first") < body.index("second") < body.index("third")


# ──────────────────────── compose_lens_path_messages ─────────────────────────


def test_compose_lens_path_empty_topic_empty_profile_no_lens_returns_empty() -> None:
    out = compose_lens_path_messages(topic_card={}, profile_card={}, lens_message=None)
    assert out == []


def test_compose_lens_path_topic_only() -> None:
    out = compose_lens_path_messages(
        topic_card=_TOPIC, profile_card={}, lens_message=None
    )
    assert len(out) == 1
    assert out[0]["role"] == "system"
    assert "Topic card:" in out[0]["content"]
    assert "core_mechanism: the X mechanism" in out[0]["content"]


def test_compose_lens_path_profile_only() -> None:
    out = compose_lens_path_messages(
        topic_card={}, profile_card=_PROFILE, lens_message=None
    )
    assert len(out) == 1
    assert out[0]["role"] == "system"
    assert "User profile:" in out[0]["content"]


def test_compose_lens_path_topic_then_profile_ordering() -> None:
    out = compose_lens_path_messages(
        topic_card=_TOPIC, profile_card=_PROFILE, lens_message=None
    )
    assert len(out) == 2
    assert "Topic card:" in out[0]["content"]
    assert "User profile:" in out[1]["content"]


def test_compose_lens_path_lens_none_is_skipped() -> None:
    out = compose_lens_path_messages(
        topic_card=_TOPIC, profile_card=_PROFILE, lens_message=None
    )
    assert len(out) == 2  # no lens slot


def test_compose_lens_path_lens_empty_string_is_skipped() -> None:
    """Codex finding #3: empty string lens (disabled-but-present) is NOT emitted."""
    out = compose_lens_path_messages(
        topic_card=_TOPIC, profile_card=_PROFILE, lens_message=""
    )
    assert len(out) == 2  # no lens slot — truthy gate excludes both None and ""


def test_compose_lens_path_lens_non_empty_is_included_last() -> None:
    out = compose_lens_path_messages(
        topic_card=_TOPIC,
        profile_card=_PROFILE,
        lens_message="Focus on practical examples.",
    )
    assert len(out) == 3
    assert "Topic card:" in out[0]["content"]
    assert "User profile:" in out[1]["content"]
    assert out[2]["content"] == "Focus on practical examples."
    assert out[2]["role"] == "system"


# ────────────────────────── compose_policy_injection ─────────────────────────


def test_compose_policy_injection_normal() -> None:
    msg = compose_policy_injection(_POLICY)
    assert msg["role"] == "system"
    assert "Shape this turn as: explain" in msg["content"]
    assert "Next move: paraphrase_check" in msg["content"]


def test_compose_policy_injection_drill_down_with_content_id() -> None:
    msg = compose_policy_injection(_DRILL_POLICY)
    assert msg["role"] == "system"
    assert (
        'ask_about_content(content_id="medium::https://example.com/x")'
        in msg["content"]
    )


# ──────────────────── compose_per_turn_block_canonical ───────────────────────


def test_canonical_block_full_union_ordering() -> None:
    out = compose_per_turn_block_canonical(
        topic_card=_TOPIC,
        profile_card=_PROFILE,
        lens_message="lens text",
        policy=_POLICY,
    )
    assert len(out) == 4
    assert "Topic card:" in out[0]["content"]
    assert "User profile:" in out[1]["content"]
    assert out[2]["content"] == "lens text"
    assert "Shape this turn as: explain" in out[3]["content"]


def test_canonical_block_empty_topic_skipped_policy_still_present() -> None:
    out = compose_per_turn_block_canonical(
        topic_card={},
        profile_card={},
        lens_message=None,
        policy=_POLICY,
    )
    assert len(out) == 1
    assert "Shape this turn as:" in out[0]["content"]


# ───────────────────────── assemble_full_context ─────────────────────────────


def test_assemble_full_context_empty_history_empty_prefix() -> None:
    out = assemble_full_context(
        prompt_body="SYSTEM PROMPT",
        session_prefix=[],
        history_turns=[],
        current_turn=("hello", []),
    )
    assert out == [
        {"role": "system", "content": "SYSTEM PROMPT"},
        {"role": "user", "content": "hello"},
    ]


def test_assemble_full_context_with_prefix() -> None:
    prefix = [
        {"role": "assistant", "content": "Previous session summary..."},
        {"role": "assistant", "content": "Current date and time: ..."},
    ]
    out = assemble_full_context(
        prompt_body="SYS",
        session_prefix=prefix,
        history_turns=[],
        current_turn=("hi", []),
    )
    assert [m["content"] for m in out] == [
        "SYS",
        "Previous session summary...",
        "Current date and time: ...",
        "hi",
    ]


def test_assemble_full_context_history_includes_recorded_assistant() -> None:
    history = [
        (
            "user-1",
            [{"role": "system", "content": "topic-1"}],
            "assistant-1",
        ),
        (
            "user-2",
            [{"role": "system", "content": "topic-2"}],
            "assistant-2",
        ),
    ]
    out = assemble_full_context(
        prompt_body="SYS",
        session_prefix=[],
        history_turns=history,
        current_turn=("user-3", [{"role": "system", "content": "topic-3"}]),
    )
    assert [m["role"] for m in out] == [
        "system",
        "user",
        "system",
        "assistant",
        "user",
        "system",
        "assistant",
        "user",
        "system",
    ]
    assert [m["content"] for m in out] == [
        "SYS",
        "user-1",
        "topic-1",
        "assistant-1",
        "user-2",
        "topic-2",
        "assistant-2",
        "user-3",
        "topic-3",
    ]


def test_assemble_full_context_current_turn_has_no_trailing_assistant() -> None:
    """The whole point of current_turn — the LLM produces the assistant slot."""
    out = assemble_full_context(
        prompt_body="SYS",
        session_prefix=[],
        history_turns=[],
        current_turn=("hello", [{"role": "system", "content": "anchor"}]),
    )
    assert out[-1]["role"] == "system"
    assert out[-1]["content"] == "anchor"
    assert out[-2]["role"] == "user"


# ── Composer monkey-patch surface (anchor decision path §2.2) ────────────────


def test_compose_policy_injection_picks_up_runtime_composer_swap() -> None:
    """`compose_policy_injection` must resolve `compose_policy_message` via
    module attribute lookup at runtime, not via an import-time binding.

    Notebooks rely on patching `composers.compose_policy_message` to test
    anchor-on / no-policy variants. If `assembly.py` captures the symbol
    at import, the patch silently fails to propagate and the experiment
    runs against the unpatched composer.
    """
    from unittest.mock import patch

    from core.prompts import composers

    sentinel = "PATCHED POLICY DIRECTIVE"
    with patch.object(composers, "compose_policy_message", return_value=sentinel):
        msg = compose_policy_injection(_POLICY)

    assert msg["role"] == "system"
    assert msg["content"] == sentinel
