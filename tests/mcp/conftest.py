"""Shared fixtures for MCP tests — seed temp SQLite + ChromaDB."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from core import briefs as _briefs
from knowledge import session_store, store, vector_store


def seed_brief(briefs_dir: Path, **overrides: Any) -> _briefs.BriefRow:
    """Shared brief-seeding helper for MCP tests.

    ``overrides`` patch any of save_brief's kwargs. Defaults keep tests
    terse — only the fields under test need to be passed explicitly.
    """
    payload: dict[str, Any] = dict(
        title="Test brief",
        question="How does X work?",
        body="# Test\nBody.",
        content_ids=["c1"],
        briefs_dir=briefs_dir,
    )
    payload.update(overrides)
    return _briefs.save_brief(**payload)


@pytest.fixture
def raw_store_path(tmp_path: Path) -> Path:
    """Initialised raw_store.db with two seed articles (medium + the_batch)."""
    db_path = tmp_path / "raw_store.db"
    today = date.today()

    store.upsert_content_result(
        content_id="medium::aaa",
        source_key="medium",
        content_md=(
            "## Body\n"
            + (
                "Agent evaluation is critical because production traffic surfaces "
                "edge cases. "
            )
            * 50
        ),
        scrape_status="full",
        fetch_tier="jina",
        fetch_attempts=1,
        title="Why agent evals matter",
        author="Jane Doe",
        url="https://medium.com/@jane/why-evals",
        content_date=today,
        content_origin="newsletter",
        db_path=db_path,
    )
    store.upsert_content_result(
        content_id="the_batch::bbb",
        source_key="the_batch",
        content_md="Roundup of the week's AI papers and industry news. " * 30,
        scrape_status="full",
        fetch_tier=None,
        fetch_attempts=1,
        title="Weekly AI roundup",
        author="DeepLearning.AI",
        url="https://thebatch.example/issue-42",
        content_date=today,
        content_origin="newsletter",
        db_path=db_path,
    )
    return db_path


@pytest.fixture
def session_id_seeded() -> str:
    return "sess-2026-04-29-test"


@pytest.fixture
def sessions_path(tmp_path: Path, session_id_seeded: str) -> Path:
    """Initialised sessions.db with one seed transcript including PII."""
    db_path = tmp_path / "sessions.db"
    session_store.create_session(
        session_id=session_id_seeded,
        prompt_n_docstrings_hash="hash",
        model_config_hash="hash",
        db_path=db_path,
    )
    session_store.append_turn(
        session_id_seeded,
        "user",
        "Email me at jane@acme.org.",
        db_path=db_path,
    )
    session_store.append_turn(
        session_id_seeded,
        "assistant",
        "Sure — I'll send to jane@acme.org shortly.",
        db_path=db_path,
    )
    session_store.end_session(
        session_id_seeded, summary="Test summary.", db_path=db_path
    )
    return db_path


@pytest.fixture
def chroma_path(tmp_path: Path, raw_store_path: Path) -> Path:
    """ChromaDB seeded with the two articles' chunks."""
    cpath = tmp_path / "chroma"
    cpath.mkdir()
    for content_id in ("medium::aaa", "the_batch::bbb"):
        row = store.get_content_by_id(content_id, db_path=raw_store_path)
        assert row is not None
        vector_store.upsert_content(
            content_id=content_id,
            content_md=row.content_md,
            metadata={
                "url": row.url or "",
                "title": row.title,
                "author": row.author,
                "source_key": row.source_key,
            },
            chroma_path=cpath,
        )
    return cpath
