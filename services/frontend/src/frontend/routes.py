# src/frontend/routes.py
# FastAPI routes mounted on NiceGUI's internal FastAPI app.

import json
import logging
import uuid

from datetime import UTC, datetime
from pathlib import Path

from core.config import settings
from fastapi import Query
from fastapi.responses import FileResponse, JSONResponse
from nicegui import app

log = logging.getLogger(__name__)

# ── Static files (PWA) ───────────────────────────────────────────────────────

_STATIC_DIR = Path(__file__).parent / "static"

app.add_static_files("/static", str(_STATIC_DIR))


@app.get("/manifest.json")
async def serve_manifest() -> FileResponse:
    return FileResponse(
        _STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
    )


# ── LiveKit ───────────────────────────────────────────────────────────────────

_ROOM_PREFIX = "newsletter-"
_AGENT_NAME = "newsletter"
_ROOM_EMPTY_TIMEOUT = 5 * 60  # 5 min if nobody ever joins
# Room (and agent) survive this long after the user leaves; LiveKit default is 20s.
_ROOM_DEPARTURE_TIMEOUT = 3 * 60


@app.get("/token", response_model=None)
async def get_token(
    room: str | None = Query(default=None, description="Room name to rejoin"),
    identity: str
    | None = Query(default=None, description="Participant identity to reuse on rejoin"),
) -> dict | JSONResponse:
    """Return a LiveKit JWT and dispatch the agent to the room.

    If ``room`` is provided, issue a token for that existing room (rejoin).
    Otherwise create a fresh room with a unique name.
    """
    from livekit import api  # noqa: PLC0415
    from livekit.api import AccessToken, VideoGrants  # noqa: PLC0415

    room_name = room if room else f"{_ROOM_PREFIX}{uuid.uuid4().hex[:12]}"
    identity = identity if (room and identity) else f"user-{uuid.uuid4().hex[:8]}"

    try:
        token = (
            AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_grants(VideoGrants(room_join=True, room=room_name))
            .with_identity(identity)
            .to_jwt()
        )
    except Exception:
        log.exception("Failed to create access token")
        return JSONResponse({"error": "Failed to create access token"}, status_code=503)

    lk = api.LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        # Pre-create the room with timeout limits so orphaned rooms get cleaned up.
        # CreateRoom is idempotent — safe to call on rejoin.
        await lk.room.create_room(
            api.CreateRoomRequest(
                name=room_name,
                empty_timeout=_ROOM_EMPTY_TIMEOUT,
                departure_timeout=_ROOM_DEPARTURE_TIMEOUT,
            )
        )

        # Dispatch the agent only for new rooms — on rejoin the agent is
        # already present (close_on_disconnect=False keeps it alive).
        if not room:
            await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(agent_name=_AGENT_NAME, room=room_name)
            )
    except Exception:
        log.warning("Failed to create/dispatch room %s", room_name, exc_info=True)
    finally:
        await lk.aclose()

    return {"token": token, "url": str(settings.livekit_url), "room": room_name}


@app.get("/session/live")
async def session_live() -> dict:
    """Report whether a voice session is paused (resumable), active elsewhere, or none.

    Paused: the room exists, the agent is in it, no user is, and the agent has
    recorded who left and when in the room metadata.
    """
    from livekit import api  # noqa: PLC0415

    now = datetime.now(UTC).isoformat()
    lk = api.LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        live: list[tuple[int, dict]] = []
        for room in (await lk.room.list_rooms(api.ListRoomsRequest())).rooms:
            if not room.name.startswith(_ROOM_PREFIX):
                continue
            people = (
                await lk.room.list_participants(
                    api.ListParticipantsRequest(room=room.name)
                )
            ).participants
            found = _live_session(room, people)
            if found:
                live.append((room.creation_time, found))
        live.sort(key=lambda pair: pair[0], reverse=True)
        # At most one live session: offer the newest, close the rest.
        for _, stale in live[1:]:
            await lk.room.delete_room(api.DeleteRoomRequest(room=stale["room"]))
    finally:
        await lk.aclose()
    if not live:
        return {"state": "none", "now": now}
    return {**live[0][1], "now": now}


def _live_session(room, people) -> dict | None:
    """Classify one room as an active or paused session, or None if it can't be resumed."""
    from livekit import api  # noqa: PLC0415

    if not any(p.kind == api.ParticipantInfo.Kind.AGENT for p in people):
        return None
    users = [p for p in people if p.identity.startswith("user")]
    if users:
        return {"state": "active", "room": room.name, "identity": users[0].identity}
    left = json.loads(room.metadata) if room.metadata else {}
    if "left_at" not in left:
        return None
    return {
        "state": "paused",
        "room": room.name,
        "identity": left["left_identity"],
        "left_at": left["left_at"],
    }
