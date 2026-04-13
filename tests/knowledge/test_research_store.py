# tests/knowledge/test_research_store.py

from pathlib import Path

import pytest

from knowledge.research_store import (
    add_context,
    add_document,
    add_message,
    create_session,
    delete_session,
    get_contexts,
    get_documents,
    get_latest_document,
    get_messages,
    get_recent_sessions,
    get_recent_sessions_with_preview,
    get_session,
    remove_context,
    update_session,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "test_research.db"


# ── Sessions ─────────────────────────────────────────────────────────────────


def test_create_session(db: Path) -> None:
    sid = create_session(db_path=db)
    assert isinstance(sid, str)
    assert len(sid) == 32  # uuid4 hex


def test_get_session(db: Path) -> None:
    sid = create_session(db_path=db)
    session = get_session(sid, db_path=db)
    assert session is not None
    assert session.research_session_id == sid
    assert session.claude_session is None
    assert session.created_at is not None
    assert session.updated_at is not None


def test_get_session_not_found(db: Path) -> None:
    assert get_session("nonexistent", db_path=db) is None


def test_update_session_claude_session(db: Path) -> None:
    sid = create_session(db_path=db)
    session_before = get_session(sid, db_path=db)
    assert session_before is not None

    update_session(sid, claude_session="claude-abc-123", db_path=db)
    session_after = get_session(sid, db_path=db)
    assert session_after is not None
    assert session_after.claude_session == "claude-abc-123"
    assert session_after.updated_at >= session_before.updated_at


def test_update_session_clear_claude_session(db: Path) -> None:
    sid = create_session(db_path=db)
    update_session(sid, claude_session="claude-abc-123", db_path=db)
    assert get_session(sid, db_path=db).claude_session == "claude-abc-123"  # type: ignore[union-attr]

    # Explicitly clear to None
    update_session(sid, claude_session=None, db_path=db)
    assert get_session(sid, db_path=db).claude_session is None  # type: ignore[union-attr]


def test_update_session_bumps_updated_at(db: Path) -> None:
    sid = create_session(db_path=db)
    before = get_session(sid, db_path=db)
    assert before is not None

    update_session(sid, db_path=db)  # no fields, just bumps updated_at
    after = get_session(sid, db_path=db)
    assert after is not None
    assert after.updated_at >= before.updated_at


def test_get_recent_sessions_ordered(db: Path) -> None:
    s1 = create_session(db_path=db)
    create_session(db_path=db)
    # Update s1 to make it most recent
    update_session(s1, claude_session="x", db_path=db)

    sessions = get_recent_sessions(db_path=db)
    assert len(sessions) == 2
    assert sessions[0].research_session_id == s1  # most recently updated


def test_get_recent_sessions_limit(db: Path) -> None:
    for _ in range(5):
        create_session(db_path=db)
    sessions = get_recent_sessions(limit=3, db_path=db)
    assert len(sessions) == 3


def test_delete_session(db: Path) -> None:
    sid = create_session(db_path=db)
    delete_session(sid, db_path=db)
    assert get_session(sid, db_path=db) is None


def test_delete_session_nonexistent(db: Path) -> None:
    delete_session("nonexistent", db_path=db)  # should not raise


# ── Messages ─────────────────────────────────────────────────────────────────


def test_add_and_get_messages(db: Path) -> None:
    sid = create_session(db_path=db)
    add_message(sid, "user", "What is RAG?", db_path=db)
    add_message(sid, "claude", "RAG stands for...", db_path=db)

    msgs = get_messages(sid, db_path=db)
    assert len(msgs) == 2
    assert msgs[0].role == "user"
    assert msgs[0].content == "What is RAG?"
    assert msgs[1].role == "claude"
    assert msgs[1].content == "RAG stands for..."


def test_add_message_returns_id(db: Path) -> None:
    sid = create_session(db_path=db)
    mid1 = add_message(sid, "user", "Hello", db_path=db)
    mid2 = add_message(sid, "claude", "Hi", db_path=db)
    assert mid1 < mid2


def test_add_message_bumps_session_updated_at(db: Path) -> None:
    sid = create_session(db_path=db)
    before = get_session(sid, db_path=db)
    assert before is not None

    add_message(sid, "user", "test", db_path=db)
    after = get_session(sid, db_path=db)
    assert after is not None
    assert after.updated_at >= before.updated_at


def test_add_message_with_document_id(db: Path) -> None:
    sid = create_session(db_path=db)
    doc_id = add_document(sid, "/tmp/report.md", "# Report", db_path=db)
    add_message(sid, "claude", "I wrote a report.", document_id=doc_id, db_path=db)

    msgs = get_messages(sid, db_path=db)
    assert msgs[0].document_id == doc_id


def test_add_message_error_role(db: Path) -> None:
    sid = create_session(db_path=db)
    add_message(sid, "error", "CLI not found", db_path=db)
    msgs = get_messages(sid, db_path=db)
    assert msgs[0].role == "error"


def test_add_message_invalid_role(db: Path) -> None:
    sid = create_session(db_path=db)
    with pytest.raises(ValueError, match="Invalid role"):
        add_message(sid, "invalid_role", "test", db_path=db)


def test_get_messages_empty(db: Path) -> None:
    sid = create_session(db_path=db)
    assert get_messages(sid, db_path=db) == []


# ── Contexts ─────────────────────────────────────────────────────────────────


def test_add_and_get_contexts(db: Path) -> None:
    sid = create_session(db_path=db)
    add_context(
        sid,
        "article",
        "Meta's Token Tracking",
        source_id="medium::abc123",
        url="https://example.com/article",
        content_preview="Meta lost track of...",
        db_path=db,
    )
    add_context(
        sid,
        "codebase",
        "newsletter-assistant",
        source_id="/app/codebases/newsletter-assistant",
        db_path=db,
    )
    add_context(
        sid,
        "text",
        "Custom note",
        content_preview="Some context I pasted",
        db_path=db,
    )

    ctxs = get_contexts(sid, db_path=db)
    assert len(ctxs) == 3
    assert ctxs[0].context_type == "article"
    assert ctxs[0].source_id == "medium::abc123"
    assert ctxs[0].url == "https://example.com/article"
    assert ctxs[1].context_type == "codebase"
    assert ctxs[1].url is None
    assert ctxs[2].context_type == "text"
    assert ctxs[2].source_id is None


def test_add_context_returns_id(db: Path) -> None:
    sid = create_session(db_path=db)
    cid = add_context(sid, "text", "Note", db_path=db)
    assert isinstance(cid, int)


def test_add_context_invalid_type(db: Path) -> None:
    sid = create_session(db_path=db)
    with pytest.raises(ValueError, match="Invalid context_type"):
        add_context(sid, "invalid_type", "Bad", db_path=db)


def test_remove_context(db: Path) -> None:
    sid = create_session(db_path=db)
    cid = add_context(sid, "text", "Temporary", db_path=db)
    assert len(get_contexts(sid, db_path=db)) == 1
    remove_context(cid, db_path=db)
    assert len(get_contexts(sid, db_path=db)) == 0


def test_add_context_with_content_full(db: Path) -> None:
    sid = create_session(db_path=db)
    cid = add_context(
        sid,
        "text",
        "Custom note",
        content_full="This is the full pasted text from the user.",
        content_preview="This is the full...",
        db_path=db,
    )
    assert cid is not None
    ctxs = get_contexts(sid, db_path=db)
    assert ctxs[0].content_full == "This is the full pasted text from the user."
    assert ctxs[0].content_preview == "This is the full..."


def test_add_context_duplicate_returns_none(db: Path) -> None:
    sid = create_session(db_path=db)
    cid1 = add_context(sid, "article", "Article A", source_id="medium::abc", db_path=db)
    cid2 = add_context(
        sid, "article", "Article A again", source_id="medium::abc", db_path=db
    )
    assert cid1 is not None
    assert cid2 is None  # duplicate
    assert len(get_contexts(sid, db_path=db)) == 1


def test_add_context_duplicate_different_type_ok(db: Path) -> None:
    sid = create_session(db_path=db)
    cid1 = add_context(sid, "article", "Article", source_id="medium::abc", db_path=db)
    cid2 = add_context(sid, "codebase", "Codebase", source_id="medium::abc", db_path=db)
    assert cid1 is not None
    assert cid2 is not None  # different type, allowed


def test_add_context_text_no_source_id_allows_multiples(db: Path) -> None:
    sid = create_session(db_path=db)
    cid1 = add_context(sid, "text", "Note 1", content_full="AAA", db_path=db)
    cid2 = add_context(sid, "text", "Note 2", content_full="BBB", db_path=db)
    assert cid1 is not None
    assert cid2 is not None  # text contexts have no source_id, so no dedup


def test_remove_context_nonexistent(db: Path) -> None:
    remove_context(9999, db_path=db)  # should not raise


def test_get_contexts_empty(db: Path) -> None:
    sid = create_session(db_path=db)
    assert get_contexts(sid, db_path=db) == []


# ── Documents ────────────────────────────────────────────────────────────────


def test_add_and_get_documents(db: Path) -> None:
    sid = create_session(db_path=db)
    add_document(
        sid, "data/research_output/report.md", "# Report\nContent here", db_path=db
    )
    add_document(
        sid,
        "data/research_output/analysis.md",
        "# Analysis\nDeep dive",
        title="Analysis",
        db_path=db,
    )

    docs = get_documents(sid, db_path=db)
    assert len(docs) == 2
    assert docs[0].file_path == "data/research_output/report.md"
    assert docs[0].content == "# Report\nContent here"
    assert docs[0].title is None
    assert docs[1].title == "Analysis"


def test_add_document_returns_id(db: Path) -> None:
    sid = create_session(db_path=db)
    did = add_document(sid, "/tmp/doc.md", "content", db_path=db)
    assert isinstance(did, int)


def test_get_latest_document(db: Path) -> None:
    sid = create_session(db_path=db)
    add_document(sid, "first.md", "First", db_path=db)
    add_document(sid, "second.md", "Second", db_path=db)

    latest = get_latest_document(sid, db_path=db)
    assert latest is not None
    assert latest.file_path == "second.md"
    assert latest.content == "Second"


def test_get_latest_document_none(db: Path) -> None:
    sid = create_session(db_path=db)
    assert get_latest_document(sid, db_path=db) is None


def test_get_documents_empty(db: Path) -> None:
    sid = create_session(db_path=db)
    assert get_documents(sid, db_path=db) == []


# ── Cascade deletes ──────────────────────────────────────────────────────────


def test_delete_session_cascades_all(db: Path) -> None:
    sid = create_session(db_path=db)
    add_message(sid, "user", "Hello", db_path=db)
    add_context(sid, "article", "Test Article", source_id="medium::x", db_path=db)
    add_document(sid, "doc.md", "# Doc", db_path=db)

    delete_session(sid, db_path=db)

    assert get_session(sid, db_path=db) is None
    assert get_messages(sid, db_path=db) == []
    assert get_contexts(sid, db_path=db) == []
    assert get_documents(sid, db_path=db) == []


def test_delete_session_does_not_affect_other_sessions(db: Path) -> None:
    s1 = create_session(db_path=db)
    s2 = create_session(db_path=db)
    add_message(s1, "user", "s1 msg", db_path=db)
    add_message(s2, "user", "s2 msg", db_path=db)

    delete_session(s1, db_path=db)

    assert get_messages(s2, db_path=db)[0].content == "s2 msg"


# ── Session previews (single-query) ─────────────────────────────────────────


def test_get_recent_sessions_with_preview(db: Path) -> None:
    sid = create_session(db_path=db)
    add_context(
        sid,
        "article",
        "Meta's Token Tracking",
        source_id="medium::abc",
        db_path=db,
    )
    add_message(sid, "user", "How does token tracking work?", db_path=db)
    add_message(sid, "claude", "Token tracking works by...", db_path=db)

    previews = get_recent_sessions_with_preview(db_path=db)
    assert len(previews) == 1
    p = previews[0]
    assert p.research_session_id == sid
    assert p.first_question == "How does token tracking work?"
    assert p.article_title == "Meta's Token Tracking"
    assert p.article_source_id == "medium::abc"


def test_get_recent_sessions_with_preview_no_messages(db: Path) -> None:
    create_session(db_path=db)
    previews = get_recent_sessions_with_preview(db_path=db)
    assert len(previews) == 1
    assert previews[0].first_question is None
    assert previews[0].article_title is None


def test_get_recent_sessions_with_preview_order(db: Path) -> None:
    s1 = create_session(db_path=db)
    s2 = create_session(db_path=db)
    add_message(s1, "user", "First", db_path=db)
    add_message(s2, "user", "Second", db_path=db)
    # s1 gets bumped by the message, but s2's message is newer
    previews = get_recent_sessions_with_preview(db_path=db)
    assert previews[0].research_session_id == s2  # most recently updated
