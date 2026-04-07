# src/frontend/app.py
# NiceGUI entrypoint — importing routes and page registers their decorators.

import logging
import os

from typing import Any

from core.config import settings
from fastapi.middleware.cors import CORSMiddleware
from nicegui import app, ui

_local = not os.environ.get("APP_HOST")
logging.basicConfig(
    level=logging.DEBUG if _local else logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)

from frontend import page, routes  # noqa: F401, E402 — imported to register decorators

# CORS — allow Capacitor WebView (and local dev) to call /token
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "capacitor://localhost",  # Capacitor Android/iOS
        "http://localhost",  # Capacitor local dev
        "http://localhost:8080",  # NiceGUI local dev
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

if __name__ in ("__main__", "__mp_main__"):
    ssl_kwargs: dict[str, Any] = {}
    if os.environ.get("SSL_CERTFILE"):
        ssl_kwargs["ssl_certfile"] = os.environ["SSL_CERTFILE"]
        ssl_kwargs["ssl_keyfile"] = os.environ.get("SSL_KEYFILE")

    ui.run(
        title="Glean",
        host=os.environ.get("APP_HOST", "127.0.0.1"),
        port=int(os.environ.get("APP_PORT") or 8080),
        storage_secret=settings.storage_secret or "change-me-set-STORAGE_SECRET",
        favicon="/static/icons/icon-192x192.png",
        dark=None,
        reload=_local,
        uvicorn_reload_dirs="./services/frontend",
        # Mobile networks drop briefly during handoffs (cell tower, Wi-Fi→LTE).
        # Default 3s is too short — the browser triggers a full page reload,
        # losing UI state and interrupting the voice session. 30s gives mobile
        # connections time to recover without a visible disruption.
        reconnect_timeout=30.0,
        **ssl_kwargs,
    )
