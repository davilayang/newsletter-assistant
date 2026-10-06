"""`/token` room creation: the room must outlive a network drop (LiveKit default 20s)."""

from livekit import api


class _FakeLiveKitAPI:
    created: list[api.CreateRoomRequest] = []

    def __init__(self, **_kwargs) -> None:
        self.room = self
        self.agent_dispatch = self

    async def create_room(self, req: api.CreateRoomRequest) -> None:
        self.created.append(req)

    async def create_dispatch(self, _req) -> None:
        pass

    async def aclose(self) -> None:
        pass


async def test_room_stays_open_three_minutes_after_user_leaves(monkeypatch):
    from core.config import settings
    from frontend.routes import get_token

    monkeypatch.setattr(settings, "livekit_api_key", "key")
    monkeypatch.setattr(settings, "livekit_api_secret", "secret" * 6)
    monkeypatch.setattr(api, "LiveKitAPI", _FakeLiveKitAPI)
    _FakeLiveKitAPI.created = []

    await get_token(room=None, identity=None)

    assert [r.departure_timeout for r in _FakeLiveKitAPI.created] == [180]
