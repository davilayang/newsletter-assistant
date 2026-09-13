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
        INSERT INTO extraction_calls (
            notion_page_id, call_kind, prompt_label, prompt_sha256,
            schema_name, model, output, tokens_in, tokens_out, extracted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "page-A",
            "narrative",
            "narrative_v1",
            "0" * 64,
            None,
            "gpt-4.1-mini",
            "Core idea: X trains models. Numbers: 2x. Quote: 'ship it'.",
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


def test_load_kp_extraction_artifacts_returns_narrative_and_topic_card(kp_settings):
    """Happy path on the fixture DB: narrative + topic_card rows, no followups."""
    from knowledge.fetcher.kp_queue import load_kp_extraction_artifacts_by_page_id

    artifacts = load_kp_extraction_artifacts_by_page_id("page-A")
    assert artifacts is not None
    assert "Core idea" in artifacts.narrative_md
    assert artifacts.topic_card is not None
    assert artifacts.topic_card.extracted_title == "Best paper ever"
    # The prompt label kp reports for the topic_card row, which the caller
    # stamps as `topic_attrs.generator_version`. It can only come from the DB —
    # this repo never runs the Topic Card prompt, so there is no local default
    # to fall back on. Picking the narrative row's label instead would yield
    # "narrative_v1".
    assert artifacts.topic_card_label == "topic_card_v1"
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
    rows: tuple[tuple[str, str], ...] = (
        ("topic_card", json.dumps(topic)),
        ("followups", json.dumps(followups)),
        ("narrative", "Core idea: F. Numbers and quotes here."),
    )
    for kind, output in rows:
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
                output,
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


def test_load_kp_extraction_artifacts_exposes_narrative_md(monkeypatch, tmp_path: Path):
    """kp's narrative call is the richest of the three outputs (numbers,
    verbatim quotes, named entities) — the loader must surface it as
    `narrative_md` so the tool can speak it as the drilldown intro."""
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
        ("p-NM", "https://nm.example/", "https://nm.example/", "body", "t"),
    )
    narrative_md = "Core idea: speeds drug discovery 2x. Quote: 'ship faster'."
    topic = {
        "extracted_title": "Title NM",
        "core_mechanism": "mech",
        "best_example": "ex",
        "transferable_pattern": "pattern",
        "main_tension": "tension",
    }
    for kind, output in (
        ("narrative", narrative_md),
        ("topic_card", json.dumps(topic)),
    ):
        conn.execute(
            "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
            "prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("p-NM", kind, f"{kind}_v1", "0" * 64, "gpt-4.1-mini", output, 1, 1, "t"),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    artifacts = load_kp_extraction_artifacts_by_page_id("p-NM")
    assert artifacts is not None
    assert artifacts.narrative_md == narrative_md
    # Topic card still loads for the next-turn-memory path.
    assert artifacts.topic_card is not None


def test_load_kp_extraction_artifacts_loads_narrative_without_topic_card_row(
    monkeypatch, tmp_path: Path
):
    """Narrative present, no topic_card row → still loads (narrative is the
    required artifact); topic_card is None so its side-effect is skipped."""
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

    artifacts = load_kp_extraction_artifacts_by_page_id("p-N")
    assert artifacts is not None
    assert artifacts.narrative_md == "# Narrative"
    assert artifacts.topic_card is None


def test_load_kp_extraction_artifacts_returns_none_without_narrative_row(
    monkeypatch, tmp_path: Path
):
    """No narrative row → None (nothing to speak), even when topic_card
    exists — the caller falls through to NA's own extraction."""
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
        ("p-NT", "https://nt.example/", "https://nt.example/", "body", "t"),
    )
    topic = {
        "extracted_title": "Title NT",
        "core_mechanism": "mech",
        "best_example": "ex",
        "transferable_pattern": "pattern",
        "main_tension": "tension",
    }
    conn.execute(
        "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
        "prompt_sha256, model, output, tokens_in, tokens_out, extracted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "p-NT",
            "topic_card",
            "topic_card_v1",
            "0" * 64,
            "gpt-4.1-mini",
            json.dumps(topic),
            1,
            1,
            "t",
        ),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    assert load_kp_extraction_artifacts_by_page_id("p-NT") is None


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
    rows: tuple[tuple[str, str], ...] = (
        ("topic_card", json.dumps(valid_topic)),
        ("followups", json.dumps(invalid_followups)),
        ("narrative", "Core idea: B narrative."),
    )
    for kind, output in rows:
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
                output,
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


def test_load_kp_extraction_artifacts_renders_a_json_narrative_back_to_text(
    monkeypatch, tmp_path: Path
):
    """kp stores the narrative as json so that call can share the article's
    prompt cache with the topic-card and follow-ups calls. The voice agent still
    reads prose, so the loader renders it back into the headed sections the
    markdown rows carried — `schema_name` on the row is what says which it is."""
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
        ("p-JN", "https://jn.example/", "https://jn.example/", "body", "t"),
    )
    narrative_json = json.dumps(
        {
            "a_list_section": [
                "Model routing - a router beats one large model",
                "Latency budget - 400ms end to end",
            ],
            "a_scalar_section": "Routing to small specialists beats scaling one model.",
            "another_scalar_section": "OpenAI, vLLM, Ray Serve",
        }
    )
    conn.execute(
        "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
        "prompt_sha256, schema_name, model, output, tokens_in, tokens_out, extracted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "p-JN",
            "narrative",
            "narrative_v2",
            "0" * 64,
            "Narrative",
            "gpt-5-mini",
            narrative_json,
            1,
            1,
            "t",
        ),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    artifacts = load_kp_extraction_artifacts_by_page_id("p-JN")

    assert artifacts is not None
    assert artifacts.narrative_md == (
        "A list section (2):\n"
        "1. Model routing - a router beats one large model\n"
        "2. Latency budget - 400ms end to end\n"
        "\n"
        "A scalar section:\n"
        "Routing to small specialists beats scaling one model.\n"
        "\n"
        "Another scalar section:\n"
        "OpenAI, vLLM, Ray Serve"
    )


def test_load_kp_extraction_artifacts_skips_a_narrative_that_claims_json_but_is_not(
    monkeypatch, tmp_path: Path
):
    """A row whose `schema_name` is set but whose output will not parse is a
    producer bug. Returning it would put raw braces and escapes into the voice
    agent's context and it would speak them; returning nothing sends the caller
    to NA's own extraction, which still produces a narrative."""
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
        ("p-BAD", "https://bad.example/", "https://bad.example/", "body", "t"),
    )
    conn.execute(
        "INSERT INTO extraction_calls (notion_page_id, call_kind, prompt_label, "
        "prompt_sha256, schema_name, model, output, tokens_in, tokens_out, extracted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "p-BAD",
            "narrative",
            "narrative_v2",
            "0" * 64,
            "Narrative",
            "gpt-5-mini",
            '{"a_list_section": ["cut off mid-',
            1,
            1,
            "t",
        ),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(settings, "sibling_data_dir", db_path.parent)

    assert load_kp_extraction_artifacts_by_page_id("p-BAD") is None


def test_a_narrative_json_carrying_out_of_contract_values_yields_no_narrative():
    """The producer validates its own model; nothing validated it on arrival.

    A row can only be written by a producer whose schema rejects these — but the
    row is also just a sqlite value, and this side is the last thing between it
    and a voice agent that will read whatever it is handed. An empty list renders
    a header with nothing under it, which the agent reads as a source that had
    nothing to say rather than as a broken row; a null renders the word `None`; a
    nested object renders a Python dict repr, quotes and all.

    Handled the same way as json that will not parse at all: return nothing, so
    the caller falls through to this repo's own extraction and the listener gets
    a real narrative instead of a plausible-sounding wrong one.
    """
    from knowledge.fetcher.kp_queue import _narrative_text

    for case in (
        '{"a_list_section": []}',
        '{"a_scalar_section": null}',
        '{"a_scalar_section": 3}',
        '{"a_scalar_section": true}',
        '{"a_scalar_section": {"nested": "object"}}',
        '{"a_list_section": ["fine", 7]}',
        '{"a_scalar_section": "   "}',
    ):
        assert _narrative_text(case, "Narrative") == "", f"rendered anyway: {case}"


def test_a_well_formed_narrative_json_still_renders():
    """The guard above must not reject the shape the producer actually writes."""
    from knowledge.fetcher.kp_queue import _narrative_text

    rendered = _narrative_text(
        '{"a_scalar_section": "one sentence.", "a_list_section": ["first", "second"]}',
        "Narrative",
    )

    assert rendered == (
        "A scalar section:\none sentence.\n\nA list section (2):\n1. first\n2. second"
    )


def test_only_a_missing_discriminator_takes_the_verbatim_markdown_branch():
    """A blank discriminator must not put a json row on the speak-it-raw path.

    The markdown branch returns the column verbatim, so which values reach it
    decides whether a voice agent can end up reading braces and quotes aloud. The
    producer writes NULL for markdown and a schema name for json and nothing
    else, but the column is a sqlite value: a blank one is read as json, where a
    row that will not parse fails closed like any other.
    """
    from knowledge.fetcher.kp_queue import _narrative_text

    assert (
        _narrative_text('{"a_list_section": ["x"]}', "") == "A list section (1):\n1. x"
    )
    assert _narrative_text("Core idea:\nnot json at all.", "") == ""
    assert _narrative_text("Core idea:\nthe older shape.", None) == (
        "Core idea:\nthe older shape."
    )


def test_a_narrative_that_is_not_an_object_renders_to_nothing() -> None:
    """`render_narrative_sections` is reached by two callers, and only one of
    them narrows the type first.

    kp stored the narrative as a markdown string before it stored json, so the
    old shape is a value that still arrives, and neither caller narrows first:
    the queue.db reader passes `json.loads` output, and `extract_content`
    (`services/agent/src/agent/tools/_common.py`) passes kp's HTTP payload
    straight through. Both must degrade to "" — read as no narrative, falling
    back to the raw article — rather than raising out of a voice turn.
    """
    from knowledge.fetcher.kp_queue import render_narrative_sections

    assert render_narrative_sections("Core idea:\nthe older markdown shape.") == ""
    assert render_narrative_sections(["a", "list"]) == ""
    assert render_narrative_sections(None) == ""
