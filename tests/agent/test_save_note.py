"""Tests for save_note personal_connection extension (Task 11)."""

import asyncio

from pathlib import Path


def test_note_source_enum_offers_subscription_labels_and_other() -> None:
    """The note `source` is a constrained selection over the subscription
    display labels plus an 'Other' escape hatch — not free text the model
    can invent."""
    from typing import get_args

    from agent.tools._common import NoteSource
    from core.config_loaders import load_subscriptions

    options = set(get_args(NoteSource))
    labels = {cfg["label"] for cfg in load_subscriptions().values()}
    assert labels <= options, f"missing labels: {labels - options}"
    assert "Other" in options


def test_save_note_tool_defaults_source_to_other(tmp_path: Path, monkeypatch) -> None:
    """When the agent omits `source`, the chip is the neutral 'Other', not a
    misleading default like 'medium'."""
    import core.notes as notes_module

    monkeypatch.setattr(notes_module, "NOTES_DIR", tmp_path)

    from agent.tools import save_note

    asyncio.run(
        save_note(
            None,
            note_text="A note where the agent did not specify a source.",
            article_title="Untagged",
            article_url="https://example.com/untagged",
        )
    )

    from core.notes import list_notes

    assert list_notes(notes_dir=tmp_path)[0].source == "Other"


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
