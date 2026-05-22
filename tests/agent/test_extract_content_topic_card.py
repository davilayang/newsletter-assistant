# tests/agent/test_extract_content_topic_card.py
# End-to-end: extract_content parses the Topic Card from the sub-agent
# output and persists it to topic_attrs.

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture()
def raw_db(tmp_path: Path) -> Path:
    return tmp_path / "test_raw.db"


@pytest.mark.asyncio
async def test_extraction_persists_topic_card_end_to_end(
    raw_db: Path, monkeypatch
) -> None:
    """A stubbed sub-agent returns extraction-with-Topic-Card; after
    extract_content runs, topic_attrs has currently-valid rows."""
    from agent.tools import _common as common_mod
    from core.llm import LLMCallResult
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    extraction_text = """Likely follow-up questions:
- What is it?

Core idea: An article about X.

Named concepts and entities: A, B, C

## Topic Card
```json
{
  "title": "Article about X",
  "core_mechanism": "The X mechanism",
  "transferable_pattern": "Apply X to your work"
}
```
"""

    fake_result = LLMCallResult(
        text=extraction_text,
        model="stub/model",
        input_tokens=10,
        output_tokens=20,
        duration_ms=1.0,
    )

    with patch(
        "core.llm.call",
        new=AsyncMock(return_value=fake_result),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,  # > MIN_EXTRACTION_CHARS
            content_id="c1",
            caller="test",
        )

    assert "<extraction>" in result
    assert get_topic_card("c1", db_path=raw_db) == {
        "title": "Article about X",
        "core_mechanism": "The X mechanism",
        "transferable_pattern": "Apply X to your work",
    }


@pytest.mark.asyncio
async def test_extraction_does_not_fail_when_topic_card_missing(
    raw_db: Path, monkeypatch
) -> None:
    """Old-style (v3) extraction without Topic Card → extraction still
    returns; topic_attrs simply gets no rows."""
    from agent.tools import _common as common_mod
    from core.llm import LLMCallResult
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    fake_result = LLMCallResult(
        text="Core idea: X.\nNamed concepts and entities: A.",
        model="stub/model",
        input_tokens=10,
        output_tokens=20,
        duration_ms=1.0,
    )

    with patch(
        "core.llm.call",
        new=AsyncMock(return_value=fake_result),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c2",
            caller="test",
        )

    assert "<extraction>" in result
    assert get_topic_card("c2", db_path=raw_db) == {}


# ---------------------------------------------------------------------------
# Active-content-id timing — Fallback A race-window fix
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_active_content_id_set_before_extraction_completes(
    raw_db: Path, monkeypatch
) -> None:
    """The active content_id must be visible while the extraction LLM call
    is still running. Otherwise a user follow-up during a long extraction
    sees a None content_id and the response policy degrades to a bare
    `Next move: drill_down` directive (Fallback A regresses to v1
    behaviour). Verifies the fix by snapshotting `_ACTIVE_CONTENT_ID_BY_SESSION`
    from inside a stubbed llm_call that hasn't returned yet."""
    from agent import tracing
    from agent.tools import _common as common_mod
    from agent.tools._common import get_active_content_id
    from core.llm import LLMCallResult
    from knowledge import store

    monkeypatch.setattr(store, "DB_PATH", raw_db)
    monkeypatch.setattr(tracing, "_session_id", "s_race")
    common_mod._ACTIVE_CONTENT_ID_BY_SESSION.pop("s_race", None)

    seen_during_llm: dict[str, str | None] = {}

    async def _llm_stub(*args, **kwargs):
        # Snapshot what get_active_content_id sees while the "extraction" is
        # still in flight. The next user turn would query this same getter.
        seen_during_llm["value"] = get_active_content_id("s_race")
        return LLMCallResult(
            text="Core idea: X.",
            model="stub",
            input_tokens=1,
            output_tokens=1,
            duration_ms=0.0,
        )

    with patch("core.llm.call", new=_llm_stub):
        await common_mod.extract_content(
            content="x" * 3000, content_id="c_race", caller="test"
        )

    assert seen_during_llm["value"] == "c_race"


@pytest.mark.asyncio
async def test_active_content_id_set_when_extraction_fails(
    raw_db: Path, monkeypatch
) -> None:
    """Even if the extraction sub-agent raises, the active content_id must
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
    """Short content skips the LLM call entirely — but the user is still
    consuming this piece and a follow-up should reach it via ask_about_content."""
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
