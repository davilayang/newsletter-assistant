from pathlib import Path

import pytest

from mcp_server import prompts


def test_deep_dive_returns_messages(corpus_path: Path):
    msgs = prompts.deep_dive(article_id="medium::aaa", db_path=corpus_path)
    assert isinstance(msgs, list)
    assert len(msgs) >= 1
    joined = "\n".join(m["content"] for m in msgs)
    assert "kos://view/article/medium::aaa/full" in joined
    assert "kos://view/article/medium::aaa/extract/claims" in joined
    assert "kos://view/article/medium::aaa/extract/conclusions" in joined
    assert "save_note" in joined or "data/notes" in joined


def test_deep_dive_unknown_article_raises(corpus_path: Path):
    with pytest.raises(LookupError):
        prompts.deep_dive(article_id="missing", db_path=corpus_path)


def test_extract_session_todos_explicit_session(
    sessions_path: Path, session_id_seeded: str
):
    msgs = prompts.extract_session_todos(
        session_id=session_id_seeded, db_path=sessions_path
    )
    joined = "\n".join(m["content"] for m in msgs)
    assert f"kos://piece/session/{session_id_seeded}" in joined
    assert "TODO.md" in joined


def test_extract_session_todos_defaults_to_most_recent_session(
    sessions_path: Path, session_id_seeded: str
):
    msgs = prompts.extract_session_todos(session_id=None, db_path=sessions_path)
    joined = "\n".join(m["content"] for m in msgs)
    assert f"kos://piece/session/{session_id_seeded}" in joined


def test_extract_session_todos_no_sessions_raises(tmp_path: Path):
    empty_db = tmp_path / "empty_sessions.db"
    from knowledge import session_store

    session_store.get_recent_sessions(limit=1, db_path=empty_db)
    with pytest.raises(LookupError):
        prompts.extract_session_todos(session_id=None, db_path=empty_db)
