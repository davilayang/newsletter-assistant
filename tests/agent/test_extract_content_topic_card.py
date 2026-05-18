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
    from agent.sub_agent import SubAgentResult
    from agent.tools import _common as common_mod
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

    fake_result = SubAgentResult(
        text=extraction_text,
        model="stub/model",
        input_tokens=10,
        output_tokens=20,
        duration_ms=1.0,
    )

    with patch(
        "agent.sub_agent.sub_agent_call",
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
    from agent.sub_agent import SubAgentResult
    from agent.tools import _common as common_mod
    from knowledge import store
    from knowledge.store import get_topic_card

    monkeypatch.setattr(store, "DB_PATH", raw_db)

    fake_result = SubAgentResult(
        text="Core idea: X.\nNamed concepts and entities: A.",
        model="stub/model",
        input_tokens=10,
        output_tokens=20,
        duration_ms=1.0,
    )

    with patch(
        "agent.sub_agent.sub_agent_call",
        new=AsyncMock(return_value=fake_result),
    ):
        result = await common_mod.extract_content(
            content="x" * 3000,
            content_id="c2",
            caller="test",
        )

    assert "<extraction>" in result
    assert get_topic_card("c2", db_path=raw_db) == {}
