import json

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


def _fetch(
    db: Path,
    sid: str,
    cid: str,
    *,
    tool: str = "fetch_subscription_item",
    ok: bool = True,
    is_error: bool = False,
) -> None:
    # Arguments carry the id, so `tool_calls.content_id` is set even for a failed
    # fetch; only a successful result carries the marker.
    result = f"[content_id: {cid}]\n..." if ok else f"Couldn't resolve {cid}."
    ss.record_tool_call(
        sid,
        tool_name=tool,
        arguments=json.dumps({"content_id": cid}),
        result=result,
        is_error=is_error,
        db_path=db,
    )


def _say(db: Path, sid: str, *texts: str) -> None:
    for i, text in enumerate(texts):
        ss.record_message(sid, "user" if i % 2 else "assistant", text, db_path=db)


def test_returns_every_turn_uncapped(db: Path):
    _seed_session(
        db, "old", fetch_cid="src::a", turns=[("user", f"t{i}") for i in range(50)]
    )
    got = ss.get_prior_discussion("src::a", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == [f"t{i}" for i in range(50)]


def test_reopened_piece_returns_every_segment_and_nothing_else(db: Path):
    ss.create_session("old", db_path=db)
    _say(db, "old", "greeting before any fetch")
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat one", "go on")
    _fetch(db, "old", "src::y")
    _say(db, "old", "y beat one", "back to x please")
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat two")
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == ["x beat one", "go on", "x beat two"]


def test_listing_call_is_not_a_switch(db: Path):
    ss.create_session("old", db_path=db)
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat one", "what else is in the batch?")
    ss.record_tool_call(
        "old",
        tool_name="fetch_subscription",
        arguments="{}",
        result="1. Some listing",
        db_path=db,
    )
    _say(db, "old", "x beat two")
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == [
        "x beat one",
        "what else is in the batch?",
        "x beat two",
    ]


def test_failed_fetch_is_not_a_switch(db: Path):
    ss.create_session("old", db_path=db)
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat one", "open the other one")
    _fetch(db, "old", "src::y", ok=False)
    _say(db, "old", "x beat two")
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == ["x beat one", "open the other one", "x beat two"]


def test_most_recent_prior_session_wins(db: Path):
    for sid, text in (("older", "older talk"), ("newer", "newer talk")):
        ss.create_session(sid, db_path=db)
        _fetch(db, sid, "src::x")
        _say(db, sid, text)
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == ["newer talk"]


def test_refetching_the_same_piece_keeps_earlier_turns(db: Path):
    ss.create_session("old", db_path=db)
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat one")
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat two")
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == ["x beat one", "x beat two"]


def test_resume_last_piece_opens_a_segment(db: Path):
    ss.create_session("old", db_path=db)
    _fetch(db, "old", "src::y")
    _say(db, "old", "y talk")
    _fetch(db, "old", "src::x", tool="resume_last_piece")
    _say(db, "old", "x beat one")
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == ["x beat one"]


@pytest.mark.parametrize(
    "tool,is_error", [("ask_about_content", False), ("fetch_user_content", True)]
)
def test_marked_non_fetch_or_errored_call_is_not_a_switch(
    db: Path, tool: str, is_error: bool
):
    ss.create_session("old", db_path=db)
    _fetch(db, "old", "src::x")
    _say(db, "old", "x beat one")
    _fetch(db, "old", "src::y", tool=tool, is_error=is_error)
    _say(db, "old", "x beat two")
    got = ss.get_prior_discussion("src::x", exclude_session_id="current", db_path=db)
    assert [t for _, t in got] == ["x beat one", "x beat two"]
