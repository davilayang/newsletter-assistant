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
    """Build a minimal kp queue.db fixture: one row extracted (with a
    `topic_card` row in `extraction_calls`), one not extracted. Schema
    mirrors kp 0.15.0 — `extraction_payload` and friends are gone; the
    Topic Card lives in `extraction_calls.output` JSON."""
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
            extraction_model            TEXT,
            extractor_label             TEXT,
            extractor_sha256            TEXT,
            tokens_in_total             INTEGER,
            tokens_out_total            INTEGER,
            langfuse_trace_id           TEXT,
            error_text                  TEXT
        );
        CREATE TABLE extraction_calls (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id  TEXT NOT NULL,
            call_kind       TEXT NOT NULL,
            prompt_label    TEXT NOT NULL,
            prompt_sha256   TEXT NOT NULL,
            schema_name     TEXT,
            model           TEXT NOT NULL,
            output          TEXT NOT NULL,
            tokens_in       INTEGER NOT NULL,
            tokens_out      INTEGER NOT NULL,
            cached_tokens   INTEGER,
            duration_ms     REAL,
            extracted_at    TEXT NOT NULL,
            node_metadata   TEXT
        );
        """
    )
    topic_card = {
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
            raw_content, extracted_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            "page-A",
            "https://arxiv.org/abs/2605.00001",
            "https://arxiv.org/abs/2605.00001",
            "arXiv",
            _RAW_BODY,
            "2026-05-30T12:00:00Z",
        ),
    )
    conn.execute(
        """
        INSERT INTO extraction_calls (
            notion_page_id, call_kind, prompt_label, prompt_sha256,
            schema_name, model, output, tokens_in, tokens_out, extracted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "page-A",
            "topic_card",
            "topic_card_v1",
            "0" * 64,
            "TopicCard",
            "gpt-4.1-mini",
            json.dumps(topic_card),
            100,
            50,
            "2026-05-30T12:00:00Z",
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


def test_load_extraction_md_picks_latest_topic_card_row(monkeypatch, tmp_path: Path):
    """LangGraph refinement can write multiple topic_card rows per page.
    The reader must use the latest (extracted_at DESC, id DESC tiebreak)."""
    from core.config import settings
    from knowledge.fetcher.kp_queue import load_extraction_md

    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id TEXT PRIMARY KEY, url TEXT NOT NULL,
            canonical_url TEXT, raw_content TEXT, extracted_at TEXT
        );
        CREATE TABLE extraction_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id TEXT NOT NULL, call_kind TEXT NOT NULL,
            prompt_label TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
            schema_name TEXT, model TEXT NOT NULL, output TEXT NOT NULL,
            tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
            cached_tokens INTEGER, duration_ms REAL,
            extracted_at TEXT NOT NULL, node_metadata TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO queue_items VALUES (?, ?, ?, ?, ?)",
        (
            "p-X",
            "https://x.example/",
            "https://x.example/",
            "body",
            "2026-06-01T00:00:00Z",
        ),
    )
    # Two topic_card rows; the second (newer) carries the right title.
    for title, ts in (
        ("OLD title", "2026-06-01T00:00:00Z"),
        ("NEW title", "2026-06-02T00:00:00Z"),
    ):
        conn.execute(
            "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "p-X",
                "topic_card",
                "topic_card_v1",
                "0" * 64,
                "gpt-4.1-mini",
                json.dumps({"extracted_title": title}),
                1,
                1,
                ts,
            ),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    md = load_extraction_md("https://x.example/")
    assert md is not None
    assert "NEW title" in md
    assert "OLD title" not in md


def test_load_extraction_md_returns_none_when_no_topic_card_row(
    monkeypatch, tmp_path: Path
):
    """Page extracted but topic_card call failed: extraction_calls has no
    topic_card row for the page (kp's three-call shape lets topic_card
    fail independently of narrative). NA falls back gracefully."""
    from core.config import settings
    from knowledge.fetcher.kp_queue import fetch, load_extraction_md

    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id TEXT PRIMARY KEY, url TEXT NOT NULL,
            canonical_url TEXT, raw_content TEXT, extracted_at TEXT
        );
        CREATE TABLE extraction_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id TEXT NOT NULL, call_kind TEXT NOT NULL,
            prompt_label TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
            schema_name TEXT, model TEXT NOT NULL, output TEXT NOT NULL,
            tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
            cached_tokens INTEGER, duration_ms REAL,
            extracted_at TEXT NOT NULL, node_metadata TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO queue_items VALUES (?, ?, ?, ?, ?)",
        (
            "p-N",
            "https://n.example/",
            "https://n.example/",
            "body of n",
            "2026-06-01T00:00:00Z",
        ),
    )
    # Narrative row only; no topic_card row for this page.
    conn.execute(
        "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "p-N",
            "narrative",
            "narrative_v1",
            "0" * 64,
            "gpt-4.1-mini",
            "# Narrative only",
            1,
            1,
            "2026-06-01T00:00:00Z",
        ),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    assert load_extraction_md("https://n.example/") is None
    # fetch still returns raw content (title falls back to empty).
    result = fetch("https://n.example/")
    assert "body of n" in result.content
    assert result.title == ""


def test_lookup_extracted_titles_reads_latest_topic_card(monkeypatch, tmp_path: Path):
    from core.config import settings
    from knowledge.fetcher.kp_queue import lookup_extracted_titles

    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id TEXT PRIMARY KEY, url TEXT NOT NULL,
            canonical_url TEXT, raw_content TEXT, extracted_at TEXT
        );
        CREATE TABLE extraction_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id TEXT NOT NULL, call_kind TEXT NOT NULL,
            prompt_label TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
            schema_name TEXT, model TEXT NOT NULL, output TEXT NOT NULL,
            tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
            cached_tokens INTEGER, duration_ms REAL,
            extracted_at TEXT NOT NULL, node_metadata TEXT
        );
        """
    )
    for pid in ("p1", "p2", "p3"):
        conn.execute(
            "INSERT INTO queue_items VALUES (?, ?, ?, ?, ?)",
            (pid, f"https://{pid}/", f"https://{pid}/", "body", "2026-06-01T00:00:00Z"),
        )
    # p1 has two topic_card rows; latest carries "p1 latest". p2 has narrative
    # only (should be omitted). p3 has one topic_card row.
    rows = [
        (
            "p1",
            "topic_card",
            json.dumps({"extracted_title": "p1 old"}),
            "2026-06-01T00:00:00Z",
        ),
        (
            "p1",
            "topic_card",
            json.dumps({"extracted_title": "p1 latest"}),
            "2026-06-02T00:00:00Z",
        ),
        ("p2", "narrative", "# narrative", "2026-06-01T00:00:00Z"),
        (
            "p3",
            "topic_card",
            json.dumps({"extracted_title": "p3 title"}),
            "2026-06-01T00:00:00Z",
        ),
    ]
    for pid, kind, output, ts in rows:
        conn.execute(
            "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, kind, "x_v1", "0" * 64, "gpt-4.1-mini", output, 1, 1, ts),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    assert lookup_extracted_titles(["p1", "p2", "p3", "p-missing"]) == {
        "p1": "p1 latest",
        "p3": "p3 title",
    }


# ---------------------------------------------------------------------------
# load_kp_extraction_artifacts_by_page_id — wires kp's 3-call outputs into NA
# ---------------------------------------------------------------------------


def test_load_kp_extraction_artifacts_returns_topic_card_and_followups(kp_settings):
    """Happy path on the fixture DB: topic_card row only, no followups row."""
    from knowledge.fetcher.kp_queue import load_kp_extraction_artifacts_by_page_id

    artifacts = load_kp_extraction_artifacts_by_page_id("page-A")
    assert artifacts is not None
    assert "Best paper ever" in artifacts.topic_card_md
    assert artifacts.topic_card is not None
    assert artifacts.topic_card.extracted_title == "Best paper ever"
    # Fixture has no followups row for page-A.
    assert artifacts.followups is None


def test_load_kp_extraction_artifacts_parses_followups_when_present(
    monkeypatch, tmp_path: Path
):
    from core.config import settings
    from knowledge.fetcher.kp_queue import load_kp_extraction_artifacts_by_page_id

    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id TEXT PRIMARY KEY, url TEXT NOT NULL,
            canonical_url TEXT, raw_content TEXT, extracted_at TEXT
        );
        CREATE TABLE extraction_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id TEXT NOT NULL, call_kind TEXT NOT NULL,
            prompt_label TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
            schema_name TEXT, model TEXT NOT NULL, output TEXT NOT NULL,
            tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
            cached_tokens INTEGER, duration_ms REAL,
            extracted_at TEXT NOT NULL, node_metadata TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO queue_items VALUES (?, ?, ?, ?, ?)",
        (
            "p-F",
            "https://f.example/",
            "https://f.example/",
            "body",
            "2026-06-01T00:00:00Z",
        ),
    )
    topic = {
        "extracted_title": "Title F",
        "core_mechanism": "mech",
        "best_example": "ex",
        "transferable_pattern": "pattern",
        "main_tension": "tension",
    }
    followups = {"questions": ["q1?", "q2?", "q3?", "q4?"]}
    for kind, output in (("topic_card", topic), ("followups", followups)):
        conn.execute(
            "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
            "prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "p-F",
                kind,
                f"{kind}_v1",
                "0" * 64,
                "gpt-4.1-mini",
                json.dumps(output),
                1,
                1,
                "2026-06-01T00:00:00Z",
            ),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    artifacts = load_kp_extraction_artifacts_by_page_id("p-F")
    assert artifacts is not None
    assert artifacts.topic_card is not None
    assert artifacts.topic_card.extracted_title == "Title F"
    assert artifacts.followups is not None
    assert artifacts.followups.questions == ["q1?", "q2?", "q3?", "q4?"]


def test_load_kp_extraction_artifacts_returns_none_without_topic_card_row(
    monkeypatch, tmp_path: Path
):
    """No topic_card row → no point publishing chips on their own."""
    from core.config import settings
    from knowledge.fetcher.kp_queue import load_kp_extraction_artifacts_by_page_id

    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id TEXT PRIMARY KEY, url TEXT NOT NULL,
            canonical_url TEXT, raw_content TEXT, extracted_at TEXT
        );
        CREATE TABLE extraction_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id TEXT NOT NULL, call_kind TEXT NOT NULL,
            prompt_label TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
            schema_name TEXT, model TEXT NOT NULL, output TEXT NOT NULL,
            tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
            cached_tokens INTEGER, duration_ms REAL,
            extracted_at TEXT NOT NULL, node_metadata TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO queue_items VALUES (?, ?, ?, ?, ?)",
        (
            "p-N",
            "https://n.example/",
            "https://n.example/",
            "body",
            "2026-06-01T00:00:00Z",
        ),
    )
    conn.execute(
        "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
        "prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "p-N",
            "narrative",
            "narrative_v1",
            "0" * 64,
            "gpt-4.1-mini",
            "# Narrative",
            1,
            1,
            "2026-06-01T00:00:00Z",
        ),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    assert load_kp_extraction_artifacts_by_page_id("p-N") is None


def test_load_kp_extraction_artifacts_tolerates_schema_invalid_followups(
    monkeypatch, tmp_path: Path
):
    """A followups row missing fields shouldn't block the TopicCard path."""
    from core.config import settings
    from knowledge.fetcher.kp_queue import load_kp_extraction_artifacts_by_page_id

    db_path = tmp_path / "queue.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE queue_items (
            notion_page_id TEXT PRIMARY KEY, url TEXT NOT NULL,
            canonical_url TEXT, raw_content TEXT, extracted_at TEXT
        );
        CREATE TABLE extraction_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notion_page_id TEXT NOT NULL, call_kind TEXT NOT NULL,
            prompt_label TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
            schema_name TEXT, model TEXT NOT NULL, output TEXT NOT NULL,
            tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
            cached_tokens INTEGER, duration_ms REAL,
            extracted_at TEXT NOT NULL, node_metadata TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO queue_items VALUES (?, ?, ?, ?, ?)",
        (
            "p-B",
            "https://b.example/",
            "https://b.example/",
            "body",
            "2026-06-01T00:00:00Z",
        ),
    )
    valid_topic = {
        "extracted_title": "Title B",
        "core_mechanism": "mech",
        "best_example": "ex",
        "transferable_pattern": "pattern",
        "main_tension": "tension",
    }
    # Schema-invalid: questions list has only 2 entries (min_length=4).
    invalid_followups = {"questions": ["q1?", "q2?"]}
    for kind, output in (("topic_card", valid_topic), ("followups", invalid_followups)):
        conn.execute(
            "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
            "prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "p-B",
                kind,
                f"{kind}_v1",
                "0" * 64,
                "gpt-4.1-mini",
                json.dumps(output),
                1,
                1,
                "2026-06-01T00:00:00Z",
            ),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    artifacts = load_kp_extraction_artifacts_by_page_id("p-B")
    assert artifacts is not None
    assert artifacts.topic_card is not None
    assert artifacts.followups is None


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
