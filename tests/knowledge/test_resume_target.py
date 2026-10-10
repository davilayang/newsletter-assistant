import json
import sqlite3

from pathlib import Path

import pytest

from knowledge import session_store as ss


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "sessions.db"


def _session(db: Path, sid: str, day: int, *, spoke: bool = True) -> None:
    # Start time set explicitly, so ordering never rests on datetime.now()
    # resolution or on the order sessions were inserted.
    ss.create_session(sid, db_path=db)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE sessions SET started_at = ? WHERE session_id = ?",
            (f"2026-10-{day:02d}T09:00:00+00:00", sid),
        )
    ss.record_message(sid, "assistant", "Evening, what shall we read?", db_path=db)
    if spoke:
        ss.record_message(sid, "user", "open the next one", db_path=db)


def _fetch(
    db: Path,
    sid: str,
    cid: str,
    *,
    tool: str = "fetch_subscription_item",
    ok: bool = True,
    prefix: str = "",
    is_error: bool = False,
    at: str | None = None,
) -> None:
    # Arguments carry the id, so `tool_calls.content_id` is filled even when the
    # fetch failed, as in production; only a successful result has the marker.
    result = f"{prefix}[content_id: {cid}]\n..." if ok else f"Couldn't resolve {cid}."
    ss.record_tool_call(
        sid,
        tool_name=tool,
        arguments=json.dumps({"content_id": cid}),
        result=result,
        is_error=is_error,
        db_path=db,
    )
    # Stamp the call half an hour into its session unless `at` says otherwise,
    # since the recorder uses the wall clock and sessions here start on fixed days.
    with sqlite3.connect(db) as conn:
        start = conn.execute(
            "SELECT started_at FROM sessions WHERE session_id = ?", (sid,)
        ).fetchone()[0]
        conn.execute(
            "UPDATE tool_calls SET timestamp = ? WHERE id = (SELECT MAX(id) FROM tool_calls)",
            (at or start.replace("T09:00", "T09:30"),),
        )


def test_returns_last_piece_of_previous_session(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_none_on_first_session(db: Path):
    _session(db, "current", 1)
    assert ss.get_resume_target("current", db_path=db) is None


def test_later_of_two_fetches_wins(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _fetch(db, "prev", "kp_queue::b", tool="fetch_user_content")
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::b", "prev")


def test_failed_fetch_is_skipped(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _fetch(db, "prev", "kp_queue::stale", ok=False)
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_errored_call_is_skipped_even_with_a_marker(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _fetch(db, "prev", "kp_queue::b", is_error=True)
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_marker_found_mid_result(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _fetch(db, "prev", "kp_queue::b", prefix="[resume] You discussed this. Offer it. ")
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::b", "prev")


@pytest.mark.parametrize("tool", ["ask_about_content", "save_note", "recall"])
def test_only_fetch_tools_count(db: Path, tool: str):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _fetch(db, "prev", "kp_queue::b", tool=tool)
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_resume_last_piece_counts_as_a_fetch(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a", tool="resume_last_piece")
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_previous_session_without_user_message_is_skipped(db: Path):
    _session(db, "older", 1)
    _fetch(db, "older", "kp_queue::a")
    _session(db, "silent", 2, spoke=False)
    _fetch(db, "silent", "kp_queue::b")
    _session(db, "current", 3)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "older")


def test_none_when_no_earlier_session_has_a_user_message(db: Path):
    _session(db, "silent", 1, spoke=False)
    _fetch(db, "silent", "kp_queue::a")
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) is None


def test_a_later_session_that_opened_nothing_does_not_drop_the_offer(db: Path):
    _session(db, "older", 1)
    _fetch(db, "older", "kp_queue::a")
    _session(db, "prev", 2)
    _session(db, "current", 3)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "older")


def test_a_later_session_whose_fetch_failed_does_not_drop_the_offer(db: Path):
    _session(db, "older", 1)
    _fetch(db, "older", "kp_queue::a")
    _session(db, "prev", 2)
    _fetch(db, "prev", "kp_queue::stale", ok=False)
    _session(db, "current", 3)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "older")


def test_none_when_no_earlier_session_opened_anything(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::stale", ok=False)
    _session(db, "current", 2)
    assert ss.get_resume_target("current", db_path=db) is None


def test_current_session_is_not_its_own_previous(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _session(db, "current", 2)
    _fetch(db, "current", "kp_queue::b")
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_ordered_by_start_time_not_insertion(db: Path):
    _session(db, "newer", 2)
    _fetch(db, "newer", "kp_queue::b")
    _session(db, "older", 1)
    _fetch(db, "older", "kp_queue::a")
    _session(db, "current", 3)
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::b", "newer")


def test_ignores_sessions_started_after_current(db: Path):
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::a")
    _session(db, "current", 2)
    _session(db, "later", 3)
    _fetch(db, "later", "kp_queue::b")
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::a", "prev")


def test_a_fetch_made_after_the_current_session_started_is_ignored(db: Path):
    # Rejoin re-resolves; what the greeting offered at the session's start
    # must still be the answer if the earlier session fetched something since.
    _session(db, "prev", 1)
    _fetch(db, "prev", "kp_queue::offered")
    _session(db, "current", 2)
    _fetch(db, "prev", "kp_queue::later", at="2026-10-02T09:15:00+00:00")
    assert ss.get_resume_target("current", db_path=db) == ("kp_queue::offered", "prev")
