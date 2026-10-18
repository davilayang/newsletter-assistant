"""`/session/live`: tell a freshly loaded page whether a voice session can be resumed.

A session is **paused** (resumable) when its room still exists, the agent is
in it, no user is, and the agent has recorded who left and when in the room
metadata. It is **active** when a user is in the room right now (another tab
or device). Anything else is **none**.
"""

import json

import pytest

from livekit import api

AGENT = api.ParticipantInfo.Kind.AGENT
LEFT = json.dumps(
    {"left_at": "2026-10-18T07:39:21+00:00", "left_identity": "user-43c9c244"}
)


class _FakeLiveKitAPI:
    rooms: list[api.Room] = []
    participants: dict[str, list[api.ParticipantInfo]] = {}
    deleted: list[str] = []

    def __init__(self, **_kwargs) -> None:
        self.room = self

    async def list_rooms(self, _req) -> api.ListRoomsResponse:
        return api.ListRoomsResponse(rooms=self.rooms)

    async def list_participants(self, req) -> api.ListParticipantsResponse:
        return api.ListParticipantsResponse(
            participants=self.participants.get(req.room, [])
        )

    async def delete_room(self, req) -> None:
        self.deleted.append(req.room)

    async def aclose(self) -> None:
        pass


def _setup(monkeypatch, rooms, participants) -> None:
    from core.config import settings

    monkeypatch.setattr(settings, "livekit_api_key", "key")
    monkeypatch.setattr(settings, "livekit_api_secret", "secret" * 6)
    monkeypatch.setattr(api, "LiveKitAPI", _FakeLiveKitAPI)
    _FakeLiveKitAPI.rooms = rooms
    _FakeLiveKitAPI.participants = participants
    _FakeLiveKitAPI.deleted = []


def _agent() -> api.ParticipantInfo:
    return api.ParticipantInfo(identity="agent-AJ_x", kind=AGENT)


async def test_room_with_agent_and_a_left_mark_is_paused(monkeypatch):
    from frontend.routes import session_live

    room = "newsletter-a184df0f1562"
    _setup(monkeypatch, [api.Room(name=room, metadata=LEFT)], {room: [_agent()]})

    got = await session_live()

    assert got["state"] == "paused"
    assert got["room"] == room
    assert got["identity"] == "user-43c9c244"
    assert got["left_at"] == "2026-10-18T07:39:21+00:00"
    assert "now" in got


async def test_room_with_a_user_in_it_is_active_with_that_identity(monkeypatch):
    from frontend.routes import session_live

    room = "newsletter-2fa167325bb5"
    user = api.ParticipantInfo(identity="user-6cd8895e")
    _setup(monkeypatch, [api.Room(name=room)], {room: [_agent(), user]})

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
        (api.Room(name="newsletter-c2617d617039"), [_agent()]),
        # Agent already gone: nothing to resume into.
        (api.Room(name="newsletter-a184df0f1562", metadata=LEFT), []),
        # Not a voice-session room.
        (api.Room(name="spike-metadata-probe", metadata=LEFT), [_agent()]),
    ],
)
async def test_rooms_that_cannot_be_resumed_report_none(monkeypatch, room, people):
    from frontend.routes import session_live

    _setup(monkeypatch, [room], {room.name: people})

    assert (await session_live())["state"] == "none"


async def test_two_resumable_rooms_offer_the_newest_and_close_the_other(monkeypatch):
    from frontend.routes import session_live

    old = api.Room(name="newsletter-old000000000", metadata=LEFT, creation_time=100)
    new = api.Room(name="newsletter-new000000000", metadata=LEFT, creation_time=200)
    _setup(monkeypatch, [old, new], {old.name: [_agent()], new.name: [_agent()]})

    got = await session_live()

    assert got["room"] == new.name
    assert _FakeLiveKitAPI.deleted == [old.name]
