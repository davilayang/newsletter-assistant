# tests/knowledge/test_fetcher_kp_queue.py
"""Unit tests for the `kp_queue_cache` fetcher tier.

The tier conforms to the standard fetcher contract — Callable[[str],
FetchResult] — and derives its queue.db path from `settings.sibling_data_dir`
via the `settings.kp_queue_db_path` property. Existence of `queue.db`
inside `sibling_data_dir` is asserted at boot by `Settings._validate_sibling_data_dir`;
these tests exercise the runtime read path against a fixture sqlite DB."""

import json
import sqlite3

from pathlib import Path

import pytest

_RAW_BODY = (
    "Full extracted raw body. Henry trains models to do X. Microsoft used "
    "this in production. Doing X lets you achieve Y. " * 5
)


@pytest.fixture
def queue_db(tmp_path: Path) -> Path:
    """Build a minimal kp queue.db fixture: one row extracted, one not."""
    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id              TEXT PRIMARY KEY,
            url                         TEXT NOT NULL,
            canonical_url               TEXT,
            content_type                TEXT,
            raw_content                 TEXT,
            fetched_at                  TEXT,
            fetch_tier                  TEXT,
            fetch_tier_log              TEXT,
            fetched_content_char_count  INTEGER,
            content_hash                TEXT,
            extracted_at                TEXT,
            extraction_prompt_label     TEXT,
            extraction_model            TEXT,
            prompt_sha256               TEXT,
            tokens_in                   INTEGER,
            tokens_out                  INTEGER,
            extraction_payload          TEXT,
            error_text                  TEXT
        );
        """
    )
    payload = {
        "extracted_title": "Best paper ever",
        "core_mechanism": "Henry trains models to do X.",
        "best_example": "Microsoft used this in production.",
        "transferable_pattern": "Doing X lets you achieve Y.",
        "main_tension": "Speed vs accuracy.",
        "candidate_tie_backs": ["RLHF", "Direct preference optimisation"],
    }
    conn.execute(
        """
        INSERT INTO queue_items (
            notion_page_id, url, canonical_url, content_type,
            raw_content, extracted_at, extraction_payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "page-A",
            "https://arxiv.org/abs/2605.00001",
            "https://arxiv.org/abs/2605.00001",
            "arXiv",
            _RAW_BODY,
            "2026-05-30T12:00:00Z",
            json.dumps(payload),
        ),
    )
    conn.execute(
        """
        INSERT INTO queue_items (
            notion_page_id, url, canonical_url, content_type
        ) VALUES (?, ?, ?, ?)
        """,
        (
            "page-B",
            "https://example.com/not-extracted",
            "https://example.com/not-extracted",
            "Article",
        ),
    )
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture
def kp_settings(monkeypatch, queue_db: Path):
    """Point `settings.sibling_data_dir` at the fixture DB's parent for one test.
    `kp_queue_db_path` is derived as `<sibling_data_dir>/queue.db`."""
    from core.config import settings

    monkeypatch.setattr(settings, "sibling_data_dir", queue_db.parent)
    yield


# ---------------------------------------------------------------------------
# fetch — the tier entry point
# ---------------------------------------------------------------------------


def test_fetch_returns_raw_content_on_hit(kp_settings):
    """Tier returns raw_content (not Topic Card) so NA's content_md holds
    the full body and ask_about_content can quote exact passages."""
    from knowledge.fetcher.kp_queue import fetch

    result = fetch("https://arxiv.org/abs/2605.00001")
    assert result.content
    # Raw body, not the composed Topic Card.
    assert "Full extracted raw body" in result.content
    assert "## Core mechanism" not in result.content
    assert result.title == "Best paper ever"
    assert not result.error


def test_fetch_returns_error_on_unknown_url(kp_settings):
    from knowledge.fetcher.kp_queue import fetch

    result = fetch("https://nowhere.example/")
    assert result.content == ""
    assert "not in kp queue cache" in (result.error or "")


def test_fetch_returns_error_when_row_not_yet_extracted(kp_settings):
    """page-B has no extracted_at → cache miss; orchestrator falls through."""
    from knowledge.fetcher.kp_queue import fetch

    result = fetch("https://example.com/not-extracted")
    assert result.content == ""
    assert "not in kp queue cache" in (result.error or "")


# ---------------------------------------------------------------------------
# load_extraction_md — Topic Card markdown used by the handler's extract_override
# ---------------------------------------------------------------------------


def test_load_extraction_md_returns_topic_card(kp_settings):
    from knowledge.fetcher.kp_queue import load_extraction_md

    md = load_extraction_md("https://arxiv.org/abs/2605.00001")
    assert md is not None
    assert "Best paper ever" in md
    assert "## Core mechanism" in md
    assert "Henry trains models" in md
    assert "## Candidate tie-backs" in md
    assert "- RLHF" in md


def test_load_extraction_md_returns_none_for_unknown_url(kp_settings):
    from knowledge.fetcher.kp_queue import load_extraction_md

    assert load_extraction_md("https://nowhere.example/") is None


def test_load_extraction_md_returns_none_for_not_yet_extracted(kp_settings):
    from knowledge.fetcher.kp_queue import load_extraction_md

    assert load_extraction_md("https://example.com/not-extracted") is None


# ---------------------------------------------------------------------------
# lookup_notion_page_id — used by the subscription mark-consumed flow
# ---------------------------------------------------------------------------


def test_lookup_notion_page_id_hit(kp_settings):
    from knowledge.fetcher.kp_queue import lookup_notion_page_id

    assert lookup_notion_page_id("https://example.com/not-extracted") == "page-B"


def test_lookup_notion_page_id_miss(kp_settings):
    from knowledge.fetcher.kp_queue import lookup_notion_page_id

    assert lookup_notion_page_id("https://nope/") is None


def test_lookup_notion_page_id_no_path(monkeypatch):
    from core.config import settings
    from knowledge.fetcher.kp_queue import lookup_notion_page_id

    monkeypatch.setattr(settings, "sibling_data_dir", None)
    assert lookup_notion_page_id("https://example.com/x") is None


# ---------------------------------------------------------------------------
# orchestrator gating — _is_tier_available
# ---------------------------------------------------------------------------


def test_kp_queue_cache_tier_available_when_path_set(monkeypatch, queue_db):
    from core.config import settings
    from knowledge.fetcher.orchestrator import _is_tier_available

    monkeypatch.setattr(settings, "sibling_data_dir", queue_db.parent)
    assert _is_tier_available("kp_queue_cache") is True


def test_kp_queue_cache_tier_dropped_when_path_unset(monkeypatch):
    from core.config import settings
    from knowledge.fetcher.orchestrator import _is_tier_available

    monkeypatch.setattr(settings, "sibling_data_dir", None)
    assert _is_tier_available("kp_queue_cache") is False
