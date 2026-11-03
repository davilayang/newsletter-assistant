import json

from datetime import datetime
from pathlib import Path

import chromadb
import pytest

from mcp_server import resources

# ── corpus_stats ──────────────────────────────────────────────────────────


def test_corpus_stats_basic_shape(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    sessions_path: Path,
    tmp_path: Path,
):
    from core.notes import save_note

    notes_dir = tmp_path / "notes"
    save_note(
        "body.",
        "Some Note",
        "https://x/a",
        session_id="s1",
        notes_dir=notes_dir,
    )

    out = resources.corpus_stats(
        corpus_path=corpus_path,
        notes_dir=notes_dir,
        sessions_path=sessions_path,
    )
    assert "articles" in out
    assert out["articles"]["medium"] >= 1
    assert out["articles"]["the_batch"] >= 1
    assert "vector_index" in out
    assert out["vector_index"]["contents"] >= 1
    assert out["notes_files"] == 1
    # sessions_path should be honoured — fixture seeded one session
    assert out["voice_sessions"]["total"] == 1
    # `as_of` is the request time, not a real ingest timestamp; assert it's
    # present and ISO-parseable.
    assert "as_of" in out
    datetime.fromisoformat(out["as_of"])


# ── article_resource ──────────────────────────────────────────────────────


def test_article_resource_returns_summary_by_default(corpus_path: Path):
    out = resources.article_resource(
        source_key="medium",
        content_id="medium::aaa",
        content="summary",
        db_path=corpus_path,
    )
    assert out["id"] == "medium::aaa"
    assert out["source"] == "medium"
    assert out["title"] == "Why agent evals matter"
    assert out["url"] == "https://medium.com/@jane/why-evals"
    assert "summary" in out
    assert "char_count" in out
    assert "content" not in out


def test_article_resource_full_includes_content(corpus_path: Path):
    out = resources.article_resource(
        source_key="medium",
        content_id="medium::aaa",
        content="full",
        db_path=corpus_path,
    )
    assert "content" in out
    assert len(out["content"]) > 0


def test_article_resource_unknown_id_raises(corpus_path: Path):
    with pytest.raises(LookupError):
        resources.article_resource(
            source_key="medium",
            content_id="does-not-exist",
            content="summary",
            db_path=corpus_path,
        )


def test_article_resource_truncates_full_content_to_budget(
    corpus_path: Path, monkeypatch
):
    monkeypatch.setattr(resources, "_FULL_CONTENT_BUDGET", 100)
    out = resources.article_resource(
        source_key="medium",
        content_id="medium::aaa",
        content="full",
        db_path=corpus_path,
    )
    assert len(out["content"]) <= 100
    assert out.get("truncated") is True


# ── vector_neighbors ──────────────────────────────────────────────────────


def test_vector_neighbors_returns_uris_and_scores(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    out = resources.vector_neighbors(
        article_id="medium::aaa",
        db_path=corpus_path,
    )
    assert out["article_id"] == "medium::aaa"
    assert isinstance(out["neighbors"], list)
    if out["neighbors"]:
        n = out["neighbors"][0]
        assert n["uri"].startswith("kos://piece/article/")
        assert "score" in n
        assert "title" in n
        assert "snippet" in n


def test_vector_neighbors_unknown_article_raises(
    corpus_path: Path, chroma: chromadb.ClientAPI
):
    with pytest.raises(LookupError):
        resources.vector_neighbors(
            article_id="does-not-exist",
            db_path=corpus_path,
        )


# ── session_transcript ────────────────────────────────────────────────────


def test_session_transcript_pii_redacted(sessions_path: Path, session_id_seeded: str):
    out = resources.session_transcript(
        session_id=session_id_seeded, db_path=sessions_path
    )
    assert out["session_id"] == session_id_seeded
    assert "summary" in out
    assert isinstance(out["turns"], list)
    assert len(out["turns"]) == 2
    serialised = json.dumps(out)
    assert "jane@acme.org" not in serialised
    assert out["pii_redactions"] >= 2


def test_session_transcript_unknown_id_raises(sessions_path: Path):
    with pytest.raises(LookupError):
        resources.session_transcript(session_id="nope", db_path=sessions_path)


def test_session_transcript_truncates_long_turns(
    sessions_path: Path, session_id_seeded: str, monkeypatch
):
    monkeypatch.setattr(resources, "_TRANSCRIPT_BUDGET", 50)
    out = resources.session_transcript(
        session_id=session_id_seeded, db_path=sessions_path
    )
    assert out.get("truncated") is True
    # PII counter must only count emails in turns we actually return,
    # plus the summary's PII (summary is "Test summary." → 0 emails).
    # Each redacted turn surfaces one email per turn; the summary has none.
    n_returned_turns = len(out["turns"])
    assert out["pii_redactions"] == n_returned_turns


# ── extract_resource ──────────────────────────────────────────────────────


# ── note_resource / notes_list_resource ──────────────────────────────────


def _seed_note(notes_dir: Path, title: str, day_iso: str, session_id: str = "s1"):
    from datetime import datetime, timezone

    from core.notes import save_note

    return save_note(
        f"{title} body.",
        title,
        f"https://example.com/{title.lower().replace(' ', '-')}",
        session_id=session_id,
        notes_dir=notes_dir,
        now=datetime.fromisoformat(f"{day_iso}T10:00:00+00:00").astimezone(
            timezone.utc
        ),
    )


def test_note_resource_aggregates_day(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    _seed_note(notes_dir, "Alpha", "2026-04-29")
    _seed_note(notes_dir, "Beta", "2026-04-29")
    _seed_note(notes_dir, "Gamma", "2026-04-30")

    out = resources.note_resource(date="2026-04-29", notes_dir=notes_dir)
    assert out["date"] == "2026-04-29"
    assert out["note_count"] == 2
    assert len(out["note_ids"]) == 2
    assert "## Alpha" in out["content"]
    assert "## Beta" in out["content"]
    assert "## Gamma" not in out["content"]


def test_note_resource_unknown_date_raises(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    with pytest.raises(LookupError):
        resources.note_resource(date="1999-01-01", notes_dir=notes_dir)


def test_notes_list_resource_returns_metadata_newest_first(tmp_path: Path):
    notes_dir = tmp_path / "notes"
    _seed_note(notes_dir, "Old", "2026-04-01")
    _seed_note(notes_dir, "New", "2026-05-01")

    out = resources.notes_list_resource(notes_dir=notes_dir)
    assert out["count"] == 2
    assert [n["title"] for n in out["notes"]] == ["New", "Old"]
    first = out["notes"][0]
    assert set(first) >= {
        "note_id",
        "date",
        "title",
        "source",
        "url",
        "session_id",
        "entities",
        "promote",
        "updated_at",
    }


# ── brief_resource / briefs_list_resource ────────────────────────────────


from tests.mcp.conftest import seed_brief as _seed_brief


def test_brief_resource_returns_full_brief(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    row = _seed_brief(briefs_dir)
    out = resources.brief_resource(brief_id=row.brief_id, briefs_dir=briefs_dir)
    assert out["brief_id"] == row.brief_id
    assert out["title"] == "Test brief"
    assert out["status"] == "drafted"
    assert out["question"] == "How does X work?"
    assert out["content_ids"] == ["c1"]
    assert out["content"].startswith("# Test")
    assert out["char_count"] == len(row.body)
    assert "drafted_at" in out


def test_brief_resource_renders_source_prose_from_related_artifacts(tmp_path: Path):
    """The brief:// handler synthesises a **Source:** line from related_artifacts
    at read time, so the downstream agent grounds on prose, not a brittle id."""
    briefs_dir = tmp_path / "briefs"
    row = _seed_brief(
        briefs_dir,
        related_artifacts=[
            {
                "content_id": "kp_queue::abc",
                "title": "Maranasati talk",
                "url": "https://notion.so/p",
                "source": "Knowledge Queue",
            }
        ],
    )
    out = resources.brief_resource(brief_id=row.brief_id, briefs_dir=briefs_dir)
    assert "**Source:**" in out["content"]
    assert "Maranasati talk" in out["content"]
    assert "https://notion.so/p" in out["content"]


def test_brief_resource_char_count_matches_served_content(tmp_path: Path):
    """char_count must describe the served `content` (body + Source prose), not
    just the stored body — else it undercounts when provenance is rendered."""
    briefs_dir = tmp_path / "briefs"
    row = _seed_brief(
        briefs_dir,
        related_artifacts=[
            {
                "content_id": "c::1",
                "title": "T",
                "url": "https://x",
                "source": "Knowledge Queue",
            }
        ],
    )
    out = resources.brief_resource(brief_id=row.brief_id, briefs_dir=briefs_dir)
    assert out["char_count"] == len(out["content"])
    assert out["char_count"] > len(row.body)


def test_brief_resource_no_source_block_without_artifacts(tmp_path: Path):
    """No related_artifacts → no Source block (no noise)."""
    briefs_dir = tmp_path / "briefs"
    row = _seed_brief(briefs_dir)  # defaults: no related_artifacts
    out = resources.brief_resource(brief_id=row.brief_id, briefs_dir=briefs_dir)
    assert "**Source:**" not in out["content"]


def test_brief_resource_unknown_id_raises(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    with pytest.raises(LookupError):
        resources.brief_resource(
            brief_id="018f0000-0000-7000-0000-000000000000",
            briefs_dir=briefs_dir,
        )


def test_briefs_list_resource_returns_metadata_only(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    a = _seed_brief(briefs_dir, title="A", question="how A?")
    b = _seed_brief(briefs_dir, title="B", question="how B?")
    out = resources.briefs_list_resource(briefs_dir=briefs_dir)
    assert out["count"] == 2
    # newest first
    assert out["briefs"][0]["brief_id"] == b.brief_id
    assert out["briefs"][1]["brief_id"] == a.brief_id
    # metadata only — no body
    assert "content" not in out["briefs"][0]


def test_briefs_list_resource_status_filter(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    a = _seed_brief(briefs_dir, title="A", question="how A?")
    b = _seed_brief(briefs_dir, title="B", question="how B?")
    # Manually rewrite a's status.
    text = a.path.read_text()
    a.path.write_text(text.replace("status: drafted", "status: done"))
    out = resources.briefs_list_resource(status="done", briefs_dir=briefs_dir)
    assert out["count"] == 1
    assert out["briefs"][0]["brief_id"] == a.brief_id
    _ = b


def test_corpus_stats_counts_briefs(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    sessions_path: Path,
    tmp_path: Path,
):
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    briefs_dir = tmp_path / "briefs"
    _seed_brief(briefs_dir)
    _seed_brief(briefs_dir, question="how B?")

    out = resources.corpus_stats(
        corpus_path=corpus_path,
        notes_dir=notes_dir,
        briefs_dir=briefs_dir,
        sessions_path=sessions_path,
    )
    assert out["briefs"] == 2


def test_corpus_stats_ignores_tempfiles_and_strays(
    corpus_path: Path,
    chroma: chromadb.ClientAPI,
    sessions_path: Path,
    tmp_path: Path,
):
    """corpus_stats count must match briefs_list count — interrupted saves
    (`.tmp_*.md`) and stray markdown files (README.md) must not inflate
    the brief count."""
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    briefs_dir = tmp_path / "briefs"
    _seed_brief(briefs_dir)

    # Simulate interrupted save (atomic-write tempfile left behind on SIGKILL).
    import os
    import tempfile

    fd, _ = tempfile.mkstemp(prefix=".tmp_", suffix=".tmp", dir=str(briefs_dir))
    os.close(fd)
    # Stray markdown file (e.g. user-dropped working file).
    (briefs_dir / "PLAN.md").write_text("just a stray markdown file")

    out = resources.corpus_stats(
        corpus_path=corpus_path,
        notes_dir=notes_dir,
        briefs_dir=briefs_dir,
        sessions_path=sessions_path,
    )
    from mcp_server.resources import briefs_list_resource

    listing = briefs_list_resource(briefs_dir=briefs_dir)
    assert out["briefs"] == listing["count"] == 1


# ── extract_resource ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_extract_resource_returns_schema(corpus_path: Path):
    from unittest.mock import AsyncMock, patch

    fake_payload = {"items": [{"text": "claim 1", "confidence": 0.9}]}
    fake_result = type(
        "R",
        (),
        {"text": json.dumps(fake_payload), "input_tokens": 1, "output_tokens": 1},
    )()

    with patch(
        "mcp_server._internal.extraction_cache.llm_call",
        new=AsyncMock(return_value=fake_result),
    ):
        out = await resources.extract_resource(
            schema="claims",
            article_id="medium::aaa",
            db_path=corpus_path,
        )
    assert out["article_id"] == "medium::aaa"
    assert out["schema"] == "claims"
    assert out["items"][0]["text"] == "claim 1"


@pytest.mark.asyncio
async def test_extract_resource_unknown_article_raises(corpus_path: Path):
    with pytest.raises(LookupError):
        await resources.extract_resource(
            schema="claims",
            article_id="does-not-exist",
            db_path=corpus_path,
        )


# ── wiki_resource ─────────────────────────────────────────────────────────


_WIKI_PAGE_MD = """\
---
entity_id: e_ah
title: Agent harness
entity_type: concept
summary: A harness for exercising agents end-to-end.
aliases: [agent harness]
related: []
sources: ['medium::https://example.com/a']
num_sources: 1
has_derived: true
updated_at: 2026-07-11
---

## From my notes

*My note on Agent harness — my note, 2026-07-10*

Real definition: end-to-end fixture that dispatches at the fetcher boundary.

## Reported

- Uses a mock dispatcher at the fetcher boundary.
"""


def _seed_wiki(tmp: Path) -> Path:
    wiki = tmp / "wiki"
    (wiki / "_index").mkdir(parents=True)
    (wiki / "agent-harness-ah.md").write_text(_WIKI_PAGE_MD, encoding="utf-8")
    resolve = {
        "schema_version": 1,
        "aliases": {"agent harness": "e_ah"},
        "entities": {
            "e_ah": {
                "name": "Agent harness",
                "type": "concept",
                "file": "agent-harness-ah.md",
                "num_sources": 1,
                "page_hash": "H1",
                "has_derived": True,
            }
        },
        "snapshot_id": "snap1",
    }
    (wiki / "_index" / "resolve.json").write_text(json.dumps(resolve), encoding="utf-8")
    return wiki


def test_wiki_resource_returns_full_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from knowledge import wiki_pages

    wiki = _seed_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    out = resources.wiki_resource(entity_id="e_ah")
    assert out["entity_id"] == "e_ah"
    assert out["title"] == "Agent harness"
    assert out["entity_type"] == "concept"
    assert out["summary"].startswith("A harness")
    assert out["num_sources"] == 1
    assert out["has_derived"] is True
    assert out["related"] == []
    assert out["sources"] == ["medium::https://example.com/a"]
    # Body carries the raw prose; sections dict carries the parsed splits.
    assert "## From my notes" in out["body"]
    assert "from_my_notes" in out["sections"]
    assert "end-to-end fixture" in out["sections"]["from_my_notes"]
    assert "reported" in out["sections"]


def test_wiki_resource_unknown_id_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from knowledge import wiki_pages

    wiki = _seed_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    with pytest.raises(LookupError):
        resources.wiki_resource(entity_id="e_missing")
