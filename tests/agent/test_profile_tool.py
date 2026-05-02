# tests/agent/test_profile_tool.py

from pathlib import Path

import pytest


def test_update_profile_add(tmp_path: Path, monkeypatch) -> None:
    """update_profile(action='add', ...) inserts a fact."""
    import knowledge.session_store as store

    db = tmp_path / "test_update_profile.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    from agent.tools.profile import _update_profile_impl

    result = _update_profile_impl(
        action="add",
        text="data engineer",
        relation="role",
    )
    assert "added" in result.lower() or "saved" in result.lower()

    facts = store.list_facts(db_path=db)
    assert len(facts) == 1
    assert facts[0].object == "data engineer"
    assert facts[0].relation == "role"


def test_update_profile_update(tmp_path: Path, monkeypatch) -> None:
    import knowledge.session_store as store

    db = tmp_path / "test_update.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    fact_id = store.add_fact(relation="role", object="old role", db_path=db)

    from agent.tools.profile import _update_profile_impl

    result = _update_profile_impl(
        action="update",
        text="new role",
        relation="role",
        fact_id=fact_id,
    )
    assert "updated" in result.lower()

    facts = store.list_facts(db_path=db)
    assert facts[0].object == "new role"


def test_update_profile_remove(tmp_path: Path, monkeypatch) -> None:
    import knowledge.session_store as store

    db = tmp_path / "test_remove.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    fact_id = store.add_fact(relation="role", object="old role", db_path=db)

    from agent.tools.profile import _update_profile_impl

    result = _update_profile_impl(
        action="remove",
        text="",
        relation="role",
        fact_id=fact_id,
    )
    assert "removed" in result.lower() or "deleted" in result.lower()

    assert store.list_facts(db_path=db) == []


def test_update_profile_unknown_relation_raises(tmp_path: Path, monkeypatch) -> None:
    """Invalid relation raises ToolError (caller-friendly)."""
    import knowledge.session_store as store

    from livekit.agents import ToolError

    db = tmp_path / "test_unknown.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    from agent.tools.profile import _update_profile_impl

    with pytest.raises(ToolError):
        _update_profile_impl(action="add", text="x", relation="bogus_relation")


def test_update_profile_unknown_action_raises(tmp_path: Path, monkeypatch) -> None:
    """Unknown action raises ToolError."""
    import knowledge.session_store as store

    from livekit.agents import ToolError

    db = tmp_path / "test_unknown_action.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    from agent.tools.profile import _update_profile_impl

    with pytest.raises(ToolError):
        _update_profile_impl(action="merge", text="x", relation="role")


def test_update_profile_add_requires_text(tmp_path: Path, monkeypatch) -> None:
    import knowledge.session_store as store

    from livekit.agents import ToolError

    db = tmp_path / "test_empty.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    from agent.tools.profile import _update_profile_impl

    with pytest.raises(ToolError):
        _update_profile_impl(action="add", text="", relation="role")


def test_update_profile_update_requires_fact_id(tmp_path: Path, monkeypatch) -> None:
    import knowledge.session_store as store

    from livekit.agents import ToolError

    db = tmp_path / "test_no_id.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    from agent.tools.profile import _update_profile_impl

    with pytest.raises(ToolError):
        _update_profile_impl(action="update", text="x", relation="role")


def test_update_profile_remove_nonexistent_returns_success(
    tmp_path: Path, monkeypatch
) -> None:
    """remove of a fact_id that doesn't exist is a silent no-op (idempotent)."""
    import knowledge.session_store as store

    db = tmp_path / "test_remove_noop.db"
    monkeypatch.setattr(store, "DB_PATH", db)

    from agent.tools.profile import _update_profile_impl

    result = _update_profile_impl(
        action="remove",
        text="",
        relation="role",
        fact_id=99999,
    )
    assert "removed" in result.lower() or "deleted" in result.lower()
