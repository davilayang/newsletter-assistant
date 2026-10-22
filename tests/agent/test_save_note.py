"""Tests for save_note personal_connection extension (Task 11)."""

from pathlib import Path


def test_save_note_with_personal_connection(tmp_path: Path, monkeypatch) -> None:
    """personal_connection appears as a bolded line under the note body."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    path = notes_module.save_note(
        content="Article about RAG chunking patterns.",
        article_title="RAG chunking",
        article_url="https://example.com/rag",
        source="Medium",
        personal_connection="Ties to dbt ingestion redesign — slot-per-table parallelism applies.",
    )

    content = Path(path).read_text()
    assert "Ties to dbt ingestion redesign" in content
    assert "**Personal connection:**" in content


def test_save_note_without_personal_connection(tmp_path: Path, monkeypatch) -> None:
    """No personal_connection (None or empty) → no line written."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    path = notes_module.save_note(
        content="Article about RAG chunking patterns.",
        article_title="RAG chunking",
        article_url="https://example.com/rag",
        source="Medium",
    )

    content = Path(path).read_text()
    assert "**Personal connection:**" not in content


def test_save_note_with_empty_personal_connection(tmp_path: Path, monkeypatch) -> None:
    """Empty string for personal_connection → treated as None (no line)."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    path = notes_module.save_note(
        content="Article body.",
        article_title="Test",
        article_url="https://example.com/x",
        source="Medium",
        personal_connection="",
    )

    content = Path(path).read_text()
    assert "**Personal connection:**" not in content


# ── tool-level anchor resolution (provenance) ────────────────────────────────


def _seed_content(store, db_path, monkeypatch, cid, *, title, url, source_key):
    monkeypatch.setattr(store, "DB_PATH", db_path)
    store.upsert_content_stub(cid, source_key, title, url=url, db_path=db_path)


def test_save_note_tool_resolves_anchor_real_url_replaces_fabricated(
    tmp_path: Path, monkeypatch
) -> None:
    """A valid content_id makes the tool write the store's url, not the
    fabricated article_url the LLM handed over."""
    import core.notes as notes_module
    import knowledge.store as store

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)
    db = tmp_path / "raw.db"
    cid = "kp_queue::389d"
    _seed_content(
        store,
        db,
        monkeypatch,
        cid,
        title="Real Title",
        url="https://real.example/article",
        source_key="kp_queue",
    )

    import asyncio

    result = asyncio.run(
        save_note(
            None,
            note_text="A long enough note body about the article.",
            article_title="Note",
            article_url="https://www.youtube.com/watch?v=kp_queue::389d",
            source="YouTube",
            content_ids=[cid],
        )
    )

    assert "saved" in result.lower()
    notes = notes_module.list_notes(notes_dir=tmp_path)
    assert notes[0].url == "https://real.example/article"
    assert "youtube.com/watch?v=kp_queue" not in notes[0].url
    assert notes[0].session_id == "s1"


def test_save_note_tool_unverified_keeps_save_drops_fabricated_url(
    tmp_path: Path, monkeypatch
) -> None:
    """No id resolves → note still saved, url empty + source flagged
    (unverified), never the fabricated string."""
    import asyncio

    import core.notes as notes_module
    import knowledge.store as store

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)
    # Empty db → nothing resolves.
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "empty.db")

    result = asyncio.run(
        save_note(
            None,
            note_text="A note about something never fetched in-session.",
            article_title="Orphan Note",
            article_url="https://knowledge-queue.example/fake",
            source="YouTube",
            content_ids=["does-not-exist"],
        )
    )

    assert "saved" in result.lower()
    notes = notes_module.list_notes(notes_dir=tmp_path)
    assert notes[0].url == ""
    assert "knowledge-queue.example" not in notes[0].url
    assert "(unverified)" in notes[0].source
    assert notes[0].session_id == "s1"


def test_save_note_tool_forwards_entities_to_frontmatter(
    tmp_path: Path, monkeypatch
) -> None:
    """Agent tool passes `entities` through to core → frontmatter."""
    import asyncio

    import core.notes as notes_module

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)

    result = asyncio.run(
        save_note(
            None,
            note_text="Body about progressive disclosure in agent harnesses." * 5,
            article_title="Agent Harness Framework",
            entities=["agent harness", "progressive disclosure"],
        )
    )
    assert "saved" in result.lower()

    (path,) = tmp_path.glob("*.md")
    text = path.read_text(encoding="utf-8")
    assert "entities:" in text
    assert "- agent harness" in text
    assert "- progressive disclosure" in text


def test_save_note_tool_caps_entities_at_five(tmp_path: Path, monkeypatch) -> None:
    """Over-tag protection: tool passthrough hard-caps at 5 items,
    preserving LLM's most-relevant-first order (cap drops from tail).
    """
    import asyncio

    import core.notes as notes_module

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)

    asyncio.run(
        save_note(
            None,
            note_text="Body." * 20,
            article_title="Over-tagged",
            entities=["a", "b", "c", "d", "e", "f", "g"],
        )
    )

    (path,) = tmp_path.glob("*.md")
    text = path.read_text(encoding="utf-8")
    import yaml

    fm = yaml.safe_load(text.split("---")[1])
    assert fm["entities"] == ["a", "b", "c", "d", "e"]
    assert "f" not in fm["entities"]
    assert "g" not in fm["entities"]


def test_save_note_tool_preserves_entity_order(tmp_path: Path, monkeypatch) -> None:
    """LLM's most-relevant-first order round-trips into frontmatter as-is
    — order carries salience signal for KP-2's primary-entity pick.
    """
    import asyncio

    import core.notes as notes_module

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)

    asyncio.run(
        save_note(
            None,
            note_text="Body about Headroom compression pipeline." * 10,
            article_title="Headroom Compression",
            entities=[
                "Headroom",
                "prefix caching",
                "context compression",
                "SmartCrusher",
            ],
        )
    )

    (path,) = tmp_path.glob("*.md")
    text = path.read_text(encoding="utf-8")
    import yaml

    fm = yaml.safe_load(text.split("---")[1])
    assert fm["entities"] == [
        "Headroom",
        "prefix caching",
        "context compression",
        "SmartCrusher",
    ]


def test_save_note_tool_confirms_with_the_title_not_the_file_path(
    tmp_path: Path, monkeypatch
) -> None:
    """The confirmation is what the agent may speak, so it names the note by
    title; the file path is internal and is never spoken."""
    import asyncio

    import core.notes as notes_module
    import knowledge.store as store

    from agent import tracing
    from agent.tools import save_note

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)
    monkeypatch.setattr(tracing, "_session_id", "s1", raising=False)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "empty.db")

    result = asyncio.run(
        save_note(
            None,
            note_text="A note body.",
            article_title="Ending AI Slop",
            content_ids=["does-not-exist"],
        )
    )

    assert result == 'Saved note: "Ending AI Slop".'
