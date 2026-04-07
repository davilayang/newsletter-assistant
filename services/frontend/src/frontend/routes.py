# src/frontend/routes.py
# FastAPI routes mounted on NiceGUI's internal FastAPI app.

import logging
import time
import uuid

from collections import defaultdict

from core.config import settings
from fastapi import Query, Request
from fastapi.responses import JSONResponse
from nicegui import app

log = logging.getLogger(__name__)

_ROOM_PREFIX = "newsletter-"
_AGENT_NAME = "newsletter"
_ROOM_EMPTY_TIMEOUT = 5 * 60  # 5 min after last participant leaves

# ── Rate limiter (in-memory, per-IP) ──────────────────────────────────────────
_RATE_LIMIT = 6  # max requests per window (429 on 7th)
_RATE_WINDOW = 60  # seconds
_rate_log: dict[str, list[float]] = defaultdict(list)


def _is_rate_limited(ip: str) -> bool:
    now = time.monotonic()
    hits = _rate_log[ip]
    # Prune expired entries
    _rate_log[ip] = [t for t in hits if now - t < _RATE_WINDOW]
    if len(_rate_log[ip]) >= _RATE_LIMIT:
        return True
    _rate_log[ip].append(now)
    return False


@app.get("/token", response_model=None)
async def get_token(
    request: Request,
    room: str | None = Query(default=None, description="Room name to rejoin"),
    identity: str
    | None = Query(default=None, description="Participant identity to reuse on rejoin"),
) -> dict | JSONResponse:
    """Return a LiveKit JWT and dispatch the agent to the room.

    If ``room`` is provided, issue a token for that existing room (rejoin).
    Otherwise create a fresh room with a unique name.
    """
    client_ip = request.client.host if request.client else "unknown"
    if _is_rate_limited(client_ip):
        log.warning("Rate limited /token request from %s", client_ip)
        return JSONResponse({"error": "Too many requests"}, status_code=429)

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
