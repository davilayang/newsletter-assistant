from pathlib import Path

import pytest

from knowledge import session_store as ss


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "sessions.db"


def _seed_session(db: Path, sid: str, *, fetch_cid: str, turns: list[tuple[str, str]]):
    ss.create_session(sid, db_path=db)
    ss.record_tool_call(
        sid,
        tool_name="fetch_user_content",
        arguments="{}",
        result=f"[content_id: {fetch_cid}]\n...",
        db_path=db,
    )
    for role, text in turns:
        ss.record_message(sid, role, text, db_path=db)


def test_returns_post_fetch_turns_of_prior_session(db: Path):
    _seed_session(
        db,
        "old",
        fetch_cid="src::a",
        turns=[
            ("assistant", "here's the summary"),
            ("user", "but does Y hold under load?"),
        ],
    )
    got = ss.get_prior_discussion("src::a", exclude_session_id="current", db_path=db)
    assert got == [
        ("assistant", "here's the summary"),
        ("user", "but does Y hold under load?"),
    ]


def test_empty_when_no_prior_session(db: Path):
    assert (
        ss.get_prior_discussion("src::never", exclude_session_id="current", db_path=db)
        == []
    )


def test_excludes_the_current_session(db: Path):
    _seed_session(
        db, "current", fetch_cid="src::a", turns=[("user", "in-progress turn")]
    )
    assert (
        ss.get_prior_discussion("src::a", exclude_session_id="current", db_path=db)
        == []
    )


def test_tail_caps_to_max_turns(db: Path):
    _seed_session(
        db, "old", fetch_cid="src::a", turns=[("user", f"t{i}") for i in range(10)]
    )
    got = ss.get_prior_discussion(
        "src::a", exclude_session_id="current", max_turns=3, db_path=db
    )
    assert [t for _, t in got] == ["t7", "t8", "t9"]
