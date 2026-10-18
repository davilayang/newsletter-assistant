"""In-memory stand-in for the LiveKit server API used by the frontend's voice routes.

`fake_livekit` patches `livekit.api.LiveKitAPI` with `FakeLiveKitAPI`, whose
class-level lists record every room created, deleted and dispatched to, and
whose `rooms` / `participants` describe what the server currently holds.
Rooms in `gone` are still listed but answer not-found, as LiveKit's room list
does for a few seconds after a room closes.
"""

import asyncio

import pytest

from livekit import api
from livekit.api.twirp_client import TwirpError, TwirpErrorCode

LEFT = {"left_at": "2026-10-18T07:39:21+00:00", "left_identity": "user-43c9c244"}


def agent(left: bool = False) -> api.ParticipantInfo:
    """The session's agent; *left* adds the attributes it sets when the user leaves."""
    return api.ParticipantInfo(
        identity="agent-AJ_x",
        kind=api.ParticipantInfo.Kind.AGENT,
        attributes=LEFT if left else {},
    )


class FakeLiveKitAPI:
    rooms: list[api.Room] = []
    participants: dict[str, list[api.ParticipantInfo]] = {}
    created: list[api.CreateRoomRequest] = []
    deleted: list[str] = []
    dispatched: list[str] = []
    gone: set[str] = set()

    def __init__(self, **_kwargs) -> None:
        self.room = self
        self.agent_dispatch = self

    async def list_rooms(self, _req) -> api.ListRoomsResponse:
        # Answer with the state at request time, then yield like a network call,
        # so concurrent callers can act on the same stale snapshot.
        snapshot = list(self.rooms)
        await asyncio.sleep(0)
        return api.ListRoomsResponse(rooms=snapshot)

    def _check(self, room: str) -> None:
        if room in self.gone:
            raise TwirpError(
                TwirpErrorCode.NOT_FOUND, "requested room does not exist", status=404
            )

    async def list_participants(self, req) -> api.ListParticipantsResponse:
        self._check(req.room)
        return api.ListParticipantsResponse(
            participants=self.participants.get(req.room, [])
        )

    async def create_room(self, req: api.CreateRoomRequest) -> None:
        self.created.append(req)
        self.rooms.append(api.Room(name=req.name))

    async def create_dispatch(self, req) -> None:
        self.dispatched.append(req.room)

    async def delete_room(self, req) -> None:
        self._check(req.room)
        self.deleted.append(req.room)
        self.rooms[:] = [r for r in self.rooms if r.name != req.room]

    async def aclose(self) -> None:
        pass


@pytest.fixture
def fake_livekit(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "livekit_api_key", "key")
    monkeypatch.setattr(settings, "livekit_api_secret", "secret" * 6)
    monkeypatch.setattr(api, "LiveKitAPI", FakeLiveKitAPI)
    FakeLiveKitAPI.rooms = []
    FakeLiveKitAPI.participants = {}
    FakeLiveKitAPI.created = []
    FakeLiveKitAPI.deleted = []
    FakeLiveKitAPI.dispatched = []
    FakeLiveKitAPI.gone = set()
    return FakeLiveKitAPI
