# tests/agent/test_extract_content_topic_card.py
# End-to-end coverage of `extract_content`'s three-call shape:
# - Narrative call (core.llm.call) produces the markdown tool result.
# - Topic Card call (core.llm.call_structured, schema=TopicCard) persists
#   to topic_attrs with `extracted_title` remapped to `title`.
# - Follow-ups call (core.llm.call_structured, schema=Followups) emits
#   chips (covered in test_publish_followups.py, not here).
#
# Failure-mode coverage: narrative-fail falls back to raw, topic-fail
# skips persistence without aborting followups, followups-fail skips
# chips without aborting topic persistence.

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from core.extraction.schemas import Followups, TopicCard
from core.llm import LLMCallResult


@pytest.fixture()
def raw_db(tmp_path: Path) -> Path:
    return tmp_path / "test_raw.db"


def _stub_narrative(text: str = "Core idea: An article about X.") -> LLMCallResult:
    return LLMCallResult(
        text=text,
        model="stub/narrative",
        input_tokens=10,
        output_tokens=20,
        duration_ms=1.0,
    )


def _stub_structured(parsed):
    """Return the (parsed_model, LLMCallResult) tuple call_structured returns."""
    return (
        parsed,
        LLMCallResult(
            text=parsed.model_dump_json(),
            model="stub/structured",
            input_tokens=10,
            output_tokens=20,
            duration_ms=1.0,
        ),
    )


def _topic_card(**overrides) -> TopicCard:
    defaults = {
        "extracted_title": "Article about X",
        "core_mechanism": "The X mechanism does Y to produce Z.",
        "best_example": "GitHub uses this pattern for code review.",
        "transferable_pattern": "Apply X to your work.",
        "main_tension": "Speed vs precision.",
    }
    defaults.update(overrides)
    return TopicCard(**defaults)


def _followups(questions: list[str] | None = None) -> Followups:
    return Followups(
        questions=questions
        or [
            "How does the mechanism scale?",
            "What's the failure mode?",
            "Who else has tried this?",
            "What does this contradict?",
        ]
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_three_call_persists_topic_card_with_title_remapped(
    raw_db: Path, monkeypatch
) -> None:
    """Topic Card call succeeds → topic_attrs gets one row per field, with
    `extracted_title` persisted as `title` (parity remap at the boundary
    for composers.py + replay consumers)."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    with (
        patch("core.llm.call", new=AsyncMock(return_value=_stub_narrative())),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    _stub_structured(_topic_card()),
                    _stub_structured(_followups()),
                ]
            ),
        ),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,  # > MIN_EXTRACTION_CHARS
            content_id="c1",
            caller="test",
        )

    assert "<extraction>" in result
    assert "Core idea" in result
    card = get_topic_card("c1", db_path=raw_db)
    # The pydantic field name `extracted_title` is remapped to `title` at
    # persist time; consumers (composers.HOOK_ANCHOR_FALLBACKS, replay,
    # apply_topic_diff's contents.title sync) keep working.
    assert card["title"] == "Article about X"
    assert card["core_mechanism"] == "The X mechanism does Y to produce Z."
    assert card["best_example"] == "GitHub uses this pattern for code review."


@pytest.mark.asyncio
async def test_three_call_skips_persistence_when_topic_call_fails(
    raw_db: Path, monkeypatch
) -> None:
    """Topic Card call raises → narrative still returns + no topic_attrs
    rows. The followups call running in parallel must NOT also abort."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    with (
        patch("core.llm.call", new=AsyncMock(return_value=_stub_narrative())),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    RuntimeError("topic_card LLM down"),
                    _stub_structured(_followups()),
                ]
            ),
        ),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_topic_fail",
            caller="test",
        )

    assert "<extraction>" in result
    assert get_topic_card("c_topic_fail", db_path=raw_db) == {}


@pytest.mark.asyncio
async def test_three_call_topic_persistence_independent_of_followups_failure(
    raw_db: Path, monkeypatch
) -> None:
    """Followups call raises → topic_attrs still persists. The two
    structured calls are deliberately independent under gather(...,
    return_exceptions=True) — failing one must not abort the other."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    with (
        patch("core.llm.call", new=AsyncMock(return_value=_stub_narrative())),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    _stub_structured(_topic_card()),
                    RuntimeError("followups LLM down"),
                ]
            ),
        ),
    ):
        await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_followups_fail",
            caller="test",
        )

    card = get_topic_card("c_followups_fail", db_path=raw_db)
    assert card["title"] == "Article about X"


@pytest.mark.asyncio
async def test_three_call_narrative_failure_falls_back_to_raw(
    raw_db: Path, monkeypatch
) -> None:
    """Narrative call is load-bearing — if it raises, fall back to raw
    content wrapped in <untrusted_content> like the v4 single-call path.
    Topic + followups must NOT fire (they'd waste tokens on a failed turn)."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    structured_mock = AsyncMock()

    with (
        patch(
            "core.llm.call",
            new=AsyncMock(side_effect=RuntimeError("narrative LLM down")),
        ),
        patch("core.llm.call_structured", new=structured_mock),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_narr_fail",
            caller="test",
        )

    assert "<untrusted_content>" in result
    assert "<extraction>" not in result
    assert get_topic_card("c_narr_fail", db_path=raw_db) == {}
    structured_mock.assert_not_called()


@pytest.mark.asyncio
async def test_three_call_both_parallel_fail_returns_narrative(
    raw_db: Path, monkeypatch
) -> None:
    """Both topic_card AND followups raising → narrative still returns,
    no topic_attrs row, no chip publish, no exception bubbles out."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    with (
        patch("core.llm.call", new=AsyncMock(return_value=_stub_narrative())),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    RuntimeError("topic down"),
                    RuntimeError("followups down"),
                ]
            ),
        ),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_both_fail",
            caller="test",
        )

    assert "<extraction>" in result
    assert "Core idea" in result
    assert get_topic_card("c_both_fail", db_path=raw_db) == {}


@pytest.mark.asyncio
async def test_three_call_persists_topic_card_with_empty_tie_backs(
    raw_db: Path, monkeypatch
) -> None:
    """`candidate_tie_backs=[]` is valid under the schema; the persist
    path must JSON-encode the empty list cleanly via `_TOPIC_LIST_ATTRIBUTES`
    handling in `apply_topic_diff`, not skip it or crash."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    card = _topic_card(candidate_tie_backs=[])

    with (
        patch("core.llm.call", new=AsyncMock(return_value=_stub_narrative())),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    _stub_structured(card),
                    _stub_structured(_followups()),
                ]
            ),
        ),
    ):
        await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_empty_tiebacks",
            caller="test",
        )

    persisted = get_topic_card("c_empty_tiebacks", db_path=raw_db)
    assert persisted["title"] == "Article about X"
    # The list-typed attribute decodes back to a Python list, not a string.
    assert persisted["candidate_tie_backs"] == []


@pytest.mark.asyncio
async def test_three_call_console_mode_skips_chip_publish(
    raw_db: Path, monkeypatch
) -> None:
    """`context=None` (console mode / test runner with no LiveKit room)
    succeeds for topic+followups but skips the chip publish branch —
    pinned because the `elif context is not None` guard at the gather
    branch is easy to break under future refactors."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    # If _publish_followups WAS called with context=None it would
    # AttributeError on `context.session.room_io.room`. Patch it to a
    # spy so we can assert it's never invoked.
    spy = AsyncMock()
    monkeypatch.setattr(common_mod, "_publish_followups", spy)

    with (
        patch("core.llm.call", new=AsyncMock(return_value=_stub_narrative())),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    _stub_structured(_topic_card()),
                    _stub_structured(_followups()),
                ]
            ),
        ),
    ):
        await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_console",
            caller="test",
            context=None,
        )

    spy.assert_not_called()
    # Topic Card still persists — only the chip-publish branch is skipped.
    assert get_topic_card("c_console", db_path=raw_db)["title"] == "Article about X"


# ---------------------------------------------------------------------------
# Active-content-id timing — Fallback A race-window fix
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_active_content_id_set_before_extraction_completes(
    raw_db: Path, monkeypatch
) -> None:
    """The active content_id must be visible while the narrative call
    is still running. Otherwise a user follow-up during a long extraction
    sees a None content_id and the response policy degrades to a bare
    `Next move: drill_down` directive (Fallback A regresses to v1
    behaviour). Verifies the fix by snapshotting `_ACTIVE_CONTENT_ID_BY_SESSION`
    from inside a stubbed narrative call that hasn't returned yet."""
    from agent import tracing
    from agent.tools import _common as common_mod
    from agent.tools._common import get_active_content_id
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    monkeypatch.setattr(tracing, "_session_id", "s_race")
    common_mod._ACTIVE_CONTENT_ID_BY_SESSION.pop("s_race", None)

    seen_during_llm: dict[str, str | None] = {}

    async def _llm_stub(*args, **kwargs):
        seen_during_llm["value"] = get_active_content_id("s_race")
        return _stub_narrative()

    with (
        patch("core.llm.call", new=_llm_stub),
        patch(
            "core.llm.call_structured",
            new=AsyncMock(
                side_effect=[
                    _stub_structured(_topic_card()),
                    _stub_structured(_followups()),
                ]
            ),
        ),
    ):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_race", caller="test"
        )

    assert seen_during_llm["value"] == "c_race"


@pytest.mark.asyncio
async def test_active_content_id_set_when_extraction_fails(
    raw_db: Path, monkeypatch
) -> None:
    """Even if the narrative call raises, the active content_id must
    still be set — content_md is already persisted by the upstream fetcher
    and ask_about_content needs the id to reach it."""
    from agent import tracing
    from agent.tools import _common as common_mod
    from agent.tools._common import get_active_content_id
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    monkeypatch.setattr(tracing, "_session_id", "s_fail")
    common_mod._ACTIVE_CONTENT_ID_BY_SESSION.pop("s_fail", None)

    with patch("core.llm.call", new=AsyncMock(side_effect=RuntimeError("LLM down"))):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_fail", caller="test"
        )

    assert get_active_content_id("s_fail") == "c_fail"


@pytest.mark.asyncio
async def test_active_content_id_set_when_content_is_short(
    raw_db: Path, monkeypatch
) -> None:
    """Short content skips all three LLM calls entirely — but the user
    is still consuming this piece and a follow-up should reach it via
    ask_about_content."""
    from agent import tracing
    from agent.tools import _common as common_mod
    from agent.tools._common import (
        MIN_EXTRACTION_CHARS,
        get_active_content_id,
    )
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    monkeypatch.setattr(tracing, "_session_id", "s_short")
    common_mod._ACTIVE_CONTENT_ID_BY_SESSION.pop("s_short", None)

    await common_mod.extract_content(
        content="x" * (MIN_EXTRACTION_CHARS - 100),
        content_id="c_short",
        caller="test",
    )

    assert get_active_content_id("s_short") == "c_short"
