# src/frontend/routes.py
# FastAPI routes mounted on NiceGUI's internal FastAPI app.

import asyncio
import logging
import uuid

from datetime import UTC, datetime
from pathlib import Path

from core.config import settings
from fastapi import Query
from fastapi.responses import FileResponse, JSONResponse
from nicegui import app
from pydantic import BaseModel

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
# Serialises closing and creating session rooms; the frontend is one process.
_lifecycle_lock = asyncio.Lock()


def _livekit_api():
    from livekit import api  # noqa: PLC0415

    return api.LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )


def _join_token(room: str, identity: str) -> str:
    from livekit.api import AccessToken, VideoGrants  # noqa: PLC0415

    return (
        AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_grants(VideoGrants(room_join=True, room=room))
        .with_identity(identity)
        .to_jwt()
    )


@app.get("/token", response_model=None)
async def get_token(
    room: str | None = Query(default=None, description="Live session room to rejoin"),
) -> dict | JSONResponse:
    """Return a LiveKit JWT for a fresh session, or for rejoining a live one.

    With ``room``: the room must still hold a paused or active session; the
    token reuses the identity the server reports, so LiveKit drops any page
    still holding the seat. The room is never created here, since LiveKit's
    idempotent create would bring a closed session's room back empty.
    Without ``room``: create a fresh room and dispatch the agent.
    """

    if room:
        lk = _livekit_api()
        try:
            live = await _live_sessions(lk)
        finally:
            await lk.aclose()
        found = next((s for s in live if s["room"] == room), None)
        if not found:
            log.info("Rejoin refused: %s holds no live session", room)
            return JSONResponse({"error": "Session ended"}, status_code=409)
        token = _join_token(room, found["identity"])
        log.info("Rejoin %s as %s", room, found["identity"])
        return {
            "token": token,
            "url": str(settings.livekit_url),
            "room": room,
        }

    room_name = f"{_ROOM_PREFIX}{uuid.uuid4().hex[:12]}"
    try:
        token = _join_token(room_name, f"user-{uuid.uuid4().hex[:8]}")
    except Exception:
        log.exception("Failed to create access token")
        return JSONResponse({"error": "Failed to create access token"}, status_code=503)

    async with _lifecycle_lock:
        return await _create_fresh_session(room_name, token)


async def _create_fresh_session(room_name: str, token: str) -> dict | JSONResponse:
    from livekit import api  # noqa: PLC0415

    lk = _livekit_api()
    try:
        # At most one live session: a fresh one closes every other session room,
        # and is not started if one won't close.
        closed = []
        try:
            for old in (await lk.room.list_rooms(api.ListRoomsRequest())).rooms:
                if old.name.startswith(_ROOM_PREFIX):
                    await _close_room(lk, old.name)
                    closed.append(old.name)
        except Exception:
            log.warning("Failed to close previous session rooms", exc_info=True)
            return JSONResponse(
                {"error": "Could not close the previous session"}, status_code=503
            )
        # Pre-create the room with timeout limits so orphaned rooms get cleaned up.
        await lk.room.create_room(
            api.CreateRoomRequest(
                name=room_name,
                empty_timeout=_ROOM_EMPTY_TIMEOUT,
                departure_timeout=_ROOM_DEPARTURE_TIMEOUT,
            )
        )
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(agent_name=_AGENT_NAME, room=room_name)
        )
        log.info("Fresh session %s started, closed %s", room_name, closed)
    except Exception:
        log.warning("Failed to create/dispatch room %s", room_name, exc_info=True)
    finally:
        await lk.aclose()

    return {"token": token, "url": str(settings.livekit_url), "room": room_name}


class SessionEnd(BaseModel):
    room: str


@app.post("/session/end", response_model=None)
async def end_session(req: SessionEnd) -> dict | JSONResponse:
    """Close the named session's room now, so End is never offered for resume.

    Names its room so an End from a stale page can't close a newer session.
    If the close fails the room still expires on the departure timeout.
    """

    if not req.room.startswith(_ROOM_PREFIX):
        return JSONResponse({"error": "Not a session room"}, status_code=400)
    async with _lifecycle_lock:
        lk = _livekit_api()
        try:
            await _close_room(lk, req.room)
        except Exception:
            log.warning("Failed to close session room %s", req.room, exc_info=True)
            return JSONResponse(
                {"error": "Could not close the session"}, status_code=503
            )
        finally:
            await lk.aclose()
    log.info("Ended session %s", req.room)
    return {"ended": req.room}


@app.get("/session/live")
async def session_live() -> dict:
    """Report whether a voice session is paused (resumable), active elsewhere, or none.

    Paused: the room exists, the agent is in it, no user is, and the agent has
    recorded who left and when on its own participant.
    """

    now = datetime.now(UTC).isoformat()
    lk = _livekit_api()
    try:
        live = await _live_sessions(lk)
        # At most one live session: offer the newest, close the rest.
        for stale in live[1:]:
            await _close_room(lk, stale["room"])
    finally:
        await lk.aclose()
    log.info(
        "Session lookup: %s %s, closed extra %s",
        live[0]["state"] if live else "none",
        live[0]["room"] if live else "-",
        [s["room"] for s in live[1:]],
    )
    if not live:
        return {"state": "none", "now": now}
    return {**live[0], "now": now}


async def _close_room(lk, name: str) -> None:
    """Delete a session room; one LiveKit already closed counts as closed."""
    from livekit import api  # noqa: PLC0415
    from livekit.api.twirp_client import TwirpError, TwirpErrorCode  # noqa: PLC0415

    try:
        await lk.room.delete_room(api.DeleteRoomRequest(room=name))
    except TwirpError as e:
        if e.code != TwirpErrorCode.NOT_FOUND:
            raise


async def _live_sessions(lk) -> list[dict]:
    """Every paused or active session room, newest first."""
    from livekit import api  # noqa: PLC0415
    from livekit.api.twirp_client import TwirpError, TwirpErrorCode  # noqa: PLC0415

    live: list[tuple[int, dict]] = []
    for room in (await lk.room.list_rooms(api.ListRoomsRequest())).rooms:
        if not room.name.startswith(_ROOM_PREFIX):
            continue
        try:
            people = (
                await lk.room.list_participants(
                    api.ListParticipantsRequest(room=room.name)
                )
            ).participants
        except TwirpError as e:
            if e.code != TwirpErrorCode.NOT_FOUND:
                raise
            continue  # closed, but list_rooms lags a few seconds behind
        found = _live_session(room, people)
        if found:
            live.append((room.creation_time, found))
    live.sort(key=lambda pair: pair[0], reverse=True)
    return [found for _, found in live]


def _live_session(room, people) -> dict | None:
    """Classify one room as an active or paused session, or None if it can't be resumed."""
    from livekit import api  # noqa: PLC0415

    agents = [p for p in people if p.kind == api.ParticipantInfo.Kind.AGENT]
    if not agents:
        return None
    users = [p for p in people if p.identity.startswith("user")]
    if users:
        return {"state": "active", "room": room.name, "identity": users[0].identity}
    # On the agent's participant, not the room metadata: list_rooms shows a
    # metadata write ~4.3s late, list_participants an attribute in ~0.1s
    # (LiveKit Cloud, 2026-10-18), and a refreshed page asks within ~1s.
    left = agents[0].attributes
    if not left.get("left_at"):
        return None
    return {
        "state": "paused",
        "room": room.name,
        "identity": left["left_identity"],
        "left_at": left["left_at"],
    }
