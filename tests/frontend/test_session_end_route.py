"""`POST /session/end`: End closes the named session's room at once.

The room is closed now rather than on the 3-minute departure timeout, so an
ended session is never offered for resume. The request names its room, so an
End sent from a stale page can't close a newer session.
"""

from livekit import api

from tests.frontend.conftest import agent


async def test_end_closes_only_the_room_it_names(fake_livekit):
    from frontend.routes import SessionEnd, end_session

    stale = api.Room(name="newsletter-a184df0f1562")
    current = api.Room(name="newsletter-2fa167325bb5")
    fake_livekit.rooms = [stale, current]
    fake_livekit.participants = {
        stale.name: [agent(left=True)],
        current.name: [agent()],
    }

    await end_session(SessionEnd(room=stale.name))

    assert fake_livekit.deleted == [stale.name]
    assert [r.name for r in fake_livekit.rooms] == [current.name]


async def test_end_refuses_a_room_that_is_not_a_voice_session(fake_livekit):
    from frontend.routes import SessionEnd, end_session

    fake_livekit.rooms = [api.Room(name="spike-metadata-probe")]

    got = await end_session(SessionEnd(room="spike-metadata-probe"))

    assert got.status_code == 400
    assert fake_livekit.deleted == []
