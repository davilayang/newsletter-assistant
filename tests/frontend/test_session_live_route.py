"""`/session/live`: tell a freshly loaded page whether a voice session can be resumed.

A session is **paused** (resumable) when its room still exists, the agent is
in it, no user is, and the agent has recorded who left and when as attributes
on its own participant. It is **active** when a user is in the room right now (another tab
or device). Anything else is **none**.
"""

import pytest

from livekit import api

from tests.frontend.conftest import agent


async def test_room_with_agent_and_a_left_mark_is_paused(fake_livekit):
    from frontend.routes import session_live

    room = "newsletter-a184df0f1562"
    _setup(fake_livekit, [api.Room(name=room)], {room: [agent(left=True)]})

    got = await session_live()

    assert got["state"] == "paused"
    assert got["room"] == room
    assert got["identity"] == "user-43c9c244"
    assert got["left_at"] == "2026-10-18T07:39:21+00:00"
    assert "now" in got


async def test_room_with_a_user_in_it_is_active_with_that_identity(fake_livekit):
    from frontend.routes import session_live

    room = "newsletter-2fa167325bb5"
    user = api.ParticipantInfo(identity="user-6cd8895e")
    _setup(fake_livekit, [api.Room(name=room)], {room: [agent(), user]})

    got = await session_live()

    assert (got["state"], got["room"], got["identity"]) == (
        "active",
        room,
        "user-6cd8895e",
    )


@pytest.mark.parametrize(
    "room, people",
    [
        # Never joined: the 2026-10-16 double-Connect orphan had an agent but no left mark.
        (api.Room(name="newsletter-c2617d617039"), [agent()]),
        # Agent already gone: nothing to resume into.
        (api.Room(name="newsletter-a184df0f1562"), []),
        # Not a voice-session room.
        (api.Room(name="spike-metadata-probe"), [agent(left=True)]),
    ],
)
async def test_rooms_that_cannot_be_resumed_report_none(fake_livekit, room, people):
    from frontend.routes import session_live

    _setup(fake_livekit, [room], {room.name: people})

    assert (await session_live())["state"] == "none"


async def test_two_resumable_rooms_offer_the_newest_and_close_the_other(fake_livekit):
    from frontend.routes import session_live

    old = api.Room(name="newsletter-old000000000", creation_time=100)
    new = api.Room(name="newsletter-new000000000", creation_time=200)
    _setup(
        fake_livekit,
        [old, new],
        {old.name: [agent(left=True)], new.name: [agent(left=True)]},
    )

    got = await session_live()

    assert got["room"] == new.name
    assert fake_livekit.deleted == [old.name]


async def test_a_room_closed_moments_ago_but_still_listed_is_skipped(fake_livekit):
    from frontend.routes import session_live

    closed = api.Room(name="newsletter-473058ca1c40", creation_time=200)
    paused = api.Room(name="newsletter-a184df0f1562", creation_time=100)
    _setup(fake_livekit, [closed, paused], {paused.name: [agent(left=True)]})
    fake_livekit.gone = {closed.name}

    got = await session_live()

    assert (got["state"], got["room"]) == ("paused", paused.name)


def _setup(fake, rooms, participants) -> None:
    fake.rooms = rooms
    fake.participants = participants
