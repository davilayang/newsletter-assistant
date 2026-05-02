import json
import sqlite3

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from mcp_server._internal.extraction_cache import (
    EXTRACTION_PROMPT_VERSION,
    SCHEMAS,
    ensure_table,
    get_or_compute_extraction,
)


def test_ensure_table_creates_schema(raw_store_path: Path):
    ensure_table(db_path=raw_store_path)
    with sqlite3.connect(raw_store_path) as conn:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='extractions'"
        )
        assert cur.fetchone() is not None


def test_schemas_constant_includes_all_four():
    assert set(SCHEMAS) == {"claims", "quotes", "data", "conclusions"}


@pytest.mark.asyncio
async def test_get_or_compute_extraction_calls_sub_agent_first_time(
    raw_store_path: Path,
):
    ensure_table(db_path=raw_store_path)
    fake_payload = {"items": [{"text": "claim 1", "confidence": 0.9}]}

    fake_result = type(
        "R",
        (),
        {
            "text": json.dumps(fake_payload),
            "input_tokens": 10,
            "output_tokens": 20,
        },
    )()

    with patch(
        "mcp_server._internal.extraction_cache.sub_agent_call",
        new=AsyncMock(return_value=fake_result),
    ) as mock_call:
        result = await get_or_compute_extraction(
            content_id="medium::aaa",
            schema="claims",
            content_md="Article body text.",
            db_path=raw_store_path,
        )

    assert mock_call.await_count == 1
    assert result["article_id"] == "medium::aaa"
    assert result["schema"] == "claims"
    assert result["items"] == fake_payload["items"]
    assert "extracted_at" in result
    assert EXTRACTION_PROMPT_VERSION  # sanity: constant exists


@pytest.mark.asyncio
async def test_get_or_compute_extraction_uses_cache_second_time(
    raw_store_path: Path,
):
    ensure_table(db_path=raw_store_path)
    fake_payload = {"items": [{"text": "cached claim"}]}
    fake_result = type(
        "R",
        (),
        {
            "text": json.dumps(fake_payload),
            "input_tokens": 10,
            "output_tokens": 20,
        },
    )()

    with patch(
        "mcp_server._internal.extraction_cache.sub_agent_call",
        new=AsyncMock(return_value=fake_result),
    ) as mock_call:
        await get_or_compute_extraction(
            content_id="medium::aaa",
            schema="claims",
            content_md="x",
            db_path=raw_store_path,
        )
        await get_or_compute_extraction(
            content_id="medium::aaa",
            schema="claims",
            content_md="x",
            db_path=raw_store_path,
        )

    assert mock_call.await_count == 1


@pytest.mark.asyncio
async def test_get_or_compute_extraction_does_not_cache_on_json_decode_failure(
    raw_store_path: Path,
):
    """A non-JSON sub_agent response must NOT be cached — otherwise the next
    call replays the bad response from cache and never retries."""
    ensure_table(db_path=raw_store_path)

    bad_result = type(
        "R",
        (),
        {
            "text": "not valid json at all",
            "input_tokens": 10,
            "output_tokens": 20,
        },
    )()

    good_payload = {"items": [{"text": "real claim"}]}
    good_result = type(
        "R",
        (),
        {
            "text": json.dumps(good_payload),
            "input_tokens": 10,
            "output_tokens": 20,
        },
    )()

    mock = AsyncMock(side_effect=[bad_result, good_result])
    with patch("mcp_server._internal.extraction_cache.sub_agent_call", new=mock):
        first = await get_or_compute_extraction(
            content_id="medium::aaa",
            schema="claims",
            content_md="x",
            db_path=raw_store_path,
        )
        second = await get_or_compute_extraction(
            content_id="medium::aaa",
            schema="claims",
            content_md="x",
            db_path=raw_store_path,
        )

    # First call returned the wrapped fallback (raw text in items[0].text).
    assert first["items"] == [{"text": "not valid json at all"}]
    # Cache must NOT have been written on parse failure — second call retried.
    assert mock.await_count == 2
    # Second call returned the parsed payload, not the fallback.
    assert second["items"] == good_payload["items"]


@pytest.mark.asyncio
async def test_invalid_schema_raises(raw_store_path: Path):
    ensure_table(db_path=raw_store_path)
    with pytest.raises(ValueError):
        await get_or_compute_extraction(
            content_id="medium::aaa",
            schema="not-a-schema",
            content_md="x",
            db_path=raw_store_path,
        )
