# src/frontend/routes.py
# FastAPI routes mounted on NiceGUI's internal FastAPI app.

from __future__ import annotations

import uuid

from core.config import settings
from fastapi import Query
from fastapi.responses import JSONResponse
from nicegui import app

_ROOM_PREFIX = "newsletter-"
_AGENT_NAME = "newsletter"


@app.get("/token", response_model=None)
async def get_token(
    room: str | None = Query(default=None, description="Room name to rejoin"),
) -> dict | JSONResponse:
    """Return a LiveKit JWT and dispatch the agent to the room.

    If ``room`` is provided, issue a token for that existing room (rejoin).
    Otherwise create a fresh room with a unique name.
    """
    from livekit import api  # noqa: PLC0415
    from livekit.api import AccessToken, VideoGrants  # noqa: PLC0415

    room_name = room if room else f"{_ROOM_PREFIX}{uuid.uuid4().hex[:12]}"

    try:
        token = (
            AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_grants(VideoGrants(room_join=True, room=room_name))
            .with_identity("user")
            .to_jwt()
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)

    # Dispatch the agent to the room so it joins when the user connects.
    # If the agent worker isn't running the dispatch is silently skipped.
    lk = api.LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(agent_name=_AGENT_NAME, room=room_name)
        )
    except Exception:
        pass  # agent worker not running — user can still join the empty room
    finally:
        await lk.aclose()

    return {"token": token, "url": str(settings.livekit_url), "room": room_name}
