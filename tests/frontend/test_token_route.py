"""`/token`: fresh sessions get a new room; resuming joins a live one and never creates.

A fresh room must outlive a network drop (LiveKit default 20s). Resume and
Take over must not create a room, because LiveKit's create is idempotent and
would bring a closed session's room back empty, and must reuse the identity
the server reports so LiveKit drops any page still holding the seat.
"""

from livekit import api

from tests.frontend.conftest import agent


def _claims(token: str):
    return api.TokenVerifier("key", "secret" * 6).verify(token)


async def test_room_stays_open_three_minutes_after_user_leaves(fake_livekit):
    from frontend.routes import get_token

    await get_token(room=None)

    assert [r.departure_timeout for r in fake_livekit.created] == [180]


async def test_resume_joins_the_paused_room_as_the_user_who_left(fake_livekit):
    from frontend.routes import get_token

    room = "newsletter-a184df0f1562"
    fake_livekit.rooms = [api.Room(name=room)]
    fake_livekit.participants = {room: [agent(left=True)]}

    got = await get_token(room=room)

    claims = _claims(got["token"])
    assert (claims.identity, claims.video.room) == ("user-43c9c244", room)
    assert fake_livekit.created == []
    assert fake_livekit.dispatched == []


async def test_resume_after_the_room_closed_is_refused_and_creates_nothing(
    fake_livekit,
):
    from frontend.routes import get_token

    got = await get_token(room="newsletter-a184df0f1562")

    assert got.status_code == 409
    assert fake_livekit.created == []


async def test_fresh_session_closes_every_other_session_room_first(fake_livekit):
    from frontend.routes import get_token

    paused = api.Room(name="newsletter-a184df0f1562")
    orphan = api.Room(name="newsletter-c2617d617039")
    other = api.Room(name="spike-metadata-probe")
    fake_livekit.rooms = [paused, orphan, other]
    fake_livekit.participants = {
        paused.name: [agent(left=True)],
        orphan.name: [agent()],
    }

    got = await get_token(room=None)

    assert sorted(fake_livekit.deleted) == [paused.name, orphan.name]
    assert [r.name for r in fake_livekit.rooms] == [other.name, got["room"]]


async def test_two_fresh_sessions_at_once_leave_one_room(fake_livekit):
    import asyncio

    from frontend.routes import get_token

    await asyncio.gather(get_token(room=None), get_token(room=None))

    assert len(fake_livekit.rooms) == 1


async def test_fresh_session_fails_without_creating_when_the_old_room_wont_close(
    fake_livekit, monkeypatch
):
    from frontend.routes import get_token

    async def refuse(_req):
        raise RuntimeError("twirp error: unavailable")

    monkeypatch.setattr(fake_livekit, "delete_room", lambda self, req: refuse(req))
    fake_livekit.rooms = [api.Room(name="newsletter-a184df0f1562")]

    got = await get_token(room=None)

    assert got.status_code == 503
    assert fake_livekit.created == []
    assert fake_livekit.dispatched == []


async def test_fresh_session_starts_when_a_listed_room_already_closed(fake_livekit):
    from frontend.routes import get_token

    closed = api.Room(name="newsletter-473058ca1c40")
    fake_livekit.rooms = [closed]
    fake_livekit.gone = {closed.name}

    got = await get_token(room=None)

    assert [r.name for r in fake_livekit.created] == [got["room"]]
    assert fake_livekit.dispatched == [got["room"]]


async def test_the_log_says_which_call_refused_and_which_started_a_session(
    fake_livekit, caplog
):
    import logging

    from frontend.routes import get_token

    ended = "newsletter-06c779aa3bde"
    paused = api.Room(name="newsletter-a184df0f1562")
    fake_livekit.rooms = [paused]
    fake_livekit.participants = {paused.name: [agent(left=True)]}

    with caplog.at_level(logging.INFO, logger="frontend.routes"):
        await get_token(room=ended)
        got = await get_token(room=None)

    assert [r.getMessage() for r in caplog.records] == [
        f"Rejoin refused: {ended} holds no live session",
        f"Fresh session {got['room']} started, closed ['{paused.name}']",
    ]
