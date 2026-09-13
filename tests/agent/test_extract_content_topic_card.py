# tests/agent/test_extract_content_topic_card.py
# End-to-end coverage of `extract_content` against knowledge-pipeline's
# extraction service:
# - The narrative payload renders to the prose returned as the tool result.
# - The topic card persists to topic_attrs with `extracted_title` remapped
#   to `title`.
# - The follow-ups emit chips (covered in test_publish_followups.py, not here).
#
# Failure-mode coverage: no narrative falls back to raw content, a missing
# topic card skips persistence without affecting follow-ups, and missing
# follow-ups skip chips without affecting topic persistence. The service
# reports all three inside a 200 rather than raising, so a voice turn keeps
# whatever did succeed.

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from core.extraction.schemas import Followups, TopicCard
from knowledge.fetcher.extract_client import ExtractionUnavailable, ExtractResult


@pytest.fixture()
def raw_db(tmp_path: Path) -> Path:
    return tmp_path / "test_raw.db"


def _call(task: str) -> dict:
    """One `calls[]` entry as the service reports it."""
    return {
        "task": task,
        "prompt_label": f"{task}_v1",
        "prompt_sha256": f"{task}_sha",
        "provider": "openai",
        "model": "stub/extract",
        "tokens_in": 10,
        "tokens_out": 20,
        "cached_tokens": 0,
        "duration_ms": 1.0,
    }


_NARRATIVE = {"core_idea": "An article about X."}


def _service_result(
    *,
    narrative: dict | None = _NARRATIVE,
    topic_card: TopicCard | None = None,
    followups: Followups | None = None,
) -> ExtractResult:
    """A `/v1/extract` response carrying only the tasks that succeeded.

    Anything passed as None comes back as a named failure rather than being
    quietly absent — that is what the service does, and it is what the agent
    branches on to decide which side effect to skip.
    """
    payloads: dict = {}
    failures: dict = {}
    for task, value in (
        ("narrative", narrative),
        ("topic_card", topic_card),
        ("followups", followups),
    ):
        if value is None:
            failures[task] = "TASK_FAILED: no reply matched the schema"
        elif isinstance(value, dict):
            payloads[task] = value
        else:
            payloads[task] = value.model_dump(mode="json")
    return ExtractResult(
        payloads=payloads,
        failures=failures,
        calls=[_call(t) for t in list(payloads) + list(failures)],
    )


def _patch_service(result: ExtractResult):
    """Patch the extraction call at its source — `extract_content` imports it
    inside the function body, so the module attribute is what binds."""
    return patch(
        "knowledge.fetcher.extract_client.extract_via_service",
        new=AsyncMock(return_value=result),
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

    with _patch_service(
        _service_result(topic_card=_topic_card(), followups=_followups())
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

    with _patch_service(_service_result(topic_card=None, followups=_followups())):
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

    with _patch_service(_service_result(topic_card=_topic_card(), followups=None)):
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
    """The narrative is load-bearing — without one there is nothing to say, so
    the turn falls back to raw content wrapped in <untrusted_content>.

    The service runs every requested task and reports what failed, so the
    sibling outputs may well have succeeded. They are still dropped: persisting
    a topic card for a turn the user heard raw content on would leave the corpus
    claiming an extraction that never reached them."""
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    with _patch_service(
        _service_result(
            narrative=None, topic_card=_topic_card(), followups=_followups()
        )
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_narr_fail",
            caller="test",
        )

    assert "<untrusted_content>" in result
    assert "<extraction>" not in result
    assert get_topic_card("c_narr_fail", db_path=raw_db) == {}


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

    with _patch_service(_service_result(topic_card=None, followups=None)):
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

    with _patch_service(_service_result(topic_card=card, followups=_followups())):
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

    # If publish_followups WAS called with context=None it would
    # AttributeError on `context.session.room_io.room`. Patch it to a
    # spy so we can assert it's never invoked.
    spy = AsyncMock()
    monkeypatch.setattr(common_mod, "publish_followups", spy)

    with _patch_service(
        _service_result(topic_card=_topic_card(), followups=_followups())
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

    async def _service_stub(*args, **kwargs):
        seen_during_llm["value"] = get_active_content_id("s_race")
        return _service_result(topic_card=_topic_card(), followups=_followups())

    with patch(
        "knowledge.fetcher.extract_client.extract_via_service", new=_service_stub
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

    with patch(
        "knowledge.fetcher.extract_client.extract_via_service",
        new=AsyncMock(side_effect=ExtractionUnavailable("service down")),
    ):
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


# ---------------------------------------------------------------------------
# core_llm_calls telemetry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_extraction_writes_one_core_llm_call_row_per_task(
    raw_db: Path, monkeypatch
) -> None:
    """Each task the service ran gets a `core_llm_calls` row under the
    `extract_<task>` caller_name.

    `eval.session_replays.recorded_tool_result` looks its canned tool output up
    by exactly these names and returns an empty string when the row is absent,
    so a drift in the name or field mapping would lose replay's inputs
    silently. Hence asserted rather than assumed.
    """
    from agent.tools import _common as common_mod
    from core.llm import state as llm_state
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    rows: list[dict] = []
    monkeypatch.setattr(
        llm_state, "_core_llm_call_sink", lambda **kwargs: rows.append(kwargs)
    )
    monkeypatch.setattr(llm_state, "_session_id_provider", lambda: "s_telemetry")

    with _patch_service(
        _service_result(topic_card=_topic_card(), followups=_followups())
    ):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_telemetry", caller="test"
        )

    by_caller = {r["caller_name"]: r for r in rows}
    assert set(by_caller) == {
        "extract_narrative",
        "extract_topic_card",
        "extract_followups",
    }

    narrative = by_caller["extract_narrative"]
    assert narrative["session_id"] == "s_telemetry"
    assert narrative["content"] == "x" * 3000
    assert "An article about X." in narrative["output"]
    # The agent reads the narrative as prose; no mirrored schema is held here,
    # so kp can add a section without a release in this repo.
    assert narrative["schema_name"] is None
    # The service returns the prompt's label and hash, never its body — filling
    # `instruction` from a local file would falsify it the moment they drift.
    assert narrative["instruction"] is None
    assert narrative["prompt_label"] == "narrative_v1"
    assert narrative["generation_hash"] == "narrative_sha"
    assert narrative["model_label"] == "stub/extract"
    assert narrative["input_tokens"] == 10
    assert narrative["output_tokens"] == 20

    assert by_caller["extract_topic_card"]["schema_name"] == "TopicCard"
    assert "Article about X" in by_caller["extract_topic_card"]["output"]
    assert by_caller["extract_followups"]["schema_name"] == "Followups"


@pytest.mark.asyncio
async def test_failed_task_records_its_call_with_an_empty_output(
    raw_db: Path, monkeypatch
) -> None:
    """A task that ran but could not complete still gets its row, with an empty
    output. The call was billed; dropping the row would hide that."""
    from agent.tools import _common as common_mod
    from core.llm import state as llm_state
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    rows: list[dict] = []
    monkeypatch.setattr(
        llm_state, "_core_llm_call_sink", lambda **kwargs: rows.append(kwargs)
    )
    monkeypatch.setattr(llm_state, "_session_id_provider", lambda: "s_partial")

    with _patch_service(_service_result(topic_card=None, followups=_followups())):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_partial", caller="test"
        )

    by_caller = {r["caller_name"]: r for r in rows}
    assert by_caller["extract_topic_card"]["output"] == ""
    assert by_caller["extract_narrative"]["output"] != ""


@pytest.mark.asyncio
async def test_no_core_llm_call_rows_without_a_session_id(
    raw_db: Path, monkeypatch
) -> None:
    """No resolvable session_id → no rows, matching how `core.llm` gates its
    own sink. There is no session for a replay to read them back against."""
    from agent.tools import _common as common_mod
    from core.llm import state as llm_state
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    rows: list[dict] = []
    monkeypatch.setattr(
        llm_state, "_core_llm_call_sink", lambda **kwargs: rows.append(kwargs)
    )
    monkeypatch.setattr(llm_state, "_session_id_provider", lambda: None)

    with _patch_service(
        _service_result(topic_card=_topic_card(), followups=_followups())
    ):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_no_session", caller="test"
        )

    assert rows == []


@pytest.mark.asyncio
async def test_a_raising_sink_does_not_break_the_turn(
    raw_db: Path, monkeypatch
) -> None:
    """Telemetry must never take down a voice turn: a sink that raises is
    logged and the extraction result is still returned."""
    from agent.tools import _common as common_mod
    from core.llm import state as llm_state
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    def _boom(**kwargs):
        raise RuntimeError("sessions.db locked")

    monkeypatch.setattr(llm_state, "_core_llm_call_sink", _boom)
    monkeypatch.setattr(llm_state, "_session_id_provider", lambda: "s_boom")

    with _patch_service(
        _service_result(topic_card=_topic_card(), followups=_followups())
    ):
        result = await common_mod.extract_content(
            content="x" * 3000, content_id="c_boom", caller="test"
        )

    assert "<extraction>" in result


@pytest.mark.asyncio
async def test_a_calls_record_missing_its_task_does_not_break_the_turn(
    raw_db: Path, monkeypatch
) -> None:
    """The same protection as a raising sink, for the record being read.

    `calls[]` is knowledge-pipeline's side of a cross-repo shape this repo reads
    untyped. A key renamed there arrives here as a `KeyError` raised *after* the
    extraction has already succeeded and been paid for — so the user would lose
    a narrative that exists, to a telemetry write.
    """
    from agent.tools import _common as common_mod
    from core.llm import state as llm_state
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    # A sink and a session id are what make the recording loop run at all;
    # without both it returns before reading any record.
    monkeypatch.setattr(llm_state, "_core_llm_call_sink", lambda **kwargs: None)
    monkeypatch.setattr(llm_state, "_session_id_provider", lambda: "s_badcall")

    result_with_bad_call = _service_result(
        topic_card=_topic_card(), followups=_followups()
    )
    result_with_bad_call.calls = [{"model": "gpt-5"}]  # no "task"

    with _patch_service(result_with_bad_call):
        result = await common_mod.extract_content(
            content="x" * 3000, content_id="c_badcall", caller="test"
        )

    assert "<extraction>" in result


# ---------------------------------------------------------------------------
# generator_version provenance
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generator_version_records_the_label_kp_actually_ran(
    raw_db: Path, monkeypatch
) -> None:
    """`topic_attrs.generator_version` must carry the prompt label
    knowledge-pipeline reports in `calls[]`, not a local setting.

    Since extraction moved to kp's `/v1/extract`, this repo never runs the
    Topic Card prompt — kp does, and reports which label it used. Stamping a
    local default writes provenance sourced from a place that no longer knows
    the answer. The two agree today only because both happen to say
    `topic_card_v1`; this asserts against a kp label that differs.
    """
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card_generator_version

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    result = _service_result(topic_card=_topic_card(), followups=_followups())
    for call in result.calls:
        if call["task"] == "topic_card":
            call["prompt_label"] = "topic_card_v2"

    with _patch_service(result):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_genver", caller="test"
        )

    assert get_topic_card_generator_version("c_genver", db_path=raw_db) == (
        "topic_card_v2"
    )


@pytest.mark.asyncio
async def test_followups_never_enter_the_agents_tool_result(
    raw_db: Path, monkeypatch
) -> None:
    """Follow-up questions go to the frontend as chips, never into the tool
    result the agent reads.

    This is what justifies the ban in
    `tests/agent/test_model_visible_consistency.py` on promising the agent a
    "Likely follow-up questions" section: no model-visible text may offer one,
    because nothing puts one there. Asserted against this repo's own behaviour
    rather than against kp's prompt, which this repo no longer owns.
    """
    from agent.tools import _common as common_mod
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    marker = "Does the mechanism survive a cold start?"
    published: list[list[str]] = []
    monkeypatch.setattr(
        common_mod,
        "spawn_publish_followups",
        lambda context, content_id, questions: published.append(questions),
    )

    with _patch_service(
        _service_result(
            topic_card=_topic_card(),
            followups=_followups([marker] * 4),
        )
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c_chips_only",
            caller="test",
            context=object(),
        )

    assert marker not in result
    assert "follow-up" not in result.lower()
    # It was not simply dropped — the chip publisher received it.
    assert published == [[marker] * 4]


@pytest.mark.asyncio
async def test_a_missing_prompt_label_warns_and_still_persists_the_card(
    raw_db: Path, monkeypatch, caplog
) -> None:
    """kp declares `prompt_label` NOT NULL, so its absence means the wire shape
    moved. The card is still worth persisting — but an empty `generator_version`
    reads as provenance, so it must not pass silently.
    """
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card, get_topic_card_generator_version

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    result = _service_result(topic_card=_topic_card(), followups=_followups())
    for call in result.calls:
        call.pop("prompt_label", None)

    with caplog.at_level("WARNING"), _patch_service(result):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_nolabel", caller="test"
        )

    assert get_topic_card("c_nolabel", db_path=raw_db)["title"] == "Article about X"
    assert get_topic_card_generator_version("c_nolabel", db_path=raw_db) == ""
    assert "no prompt_label" in caplog.text
