# src/frontend/app.py
# NiceGUI entrypoint — importing routes and page registers their decorators.

import logging
import os

from typing import Any

from core.config import settings
from nicegui import ui

_local = not os.environ.get("APP_HOST")
logging.basicConfig(
    level=logging.DEBUG if _local else logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)

from frontend import page, routes  # noqa: F401 — imported to register decorators

if __name__ in ("__main__", "__mp_main__"):
    ssl_kwargs: dict[str, Any] = {}
    if os.environ.get("SSL_CERTFILE"):
        ssl_kwargs["ssl_certfile"] = os.environ["SSL_CERTFILE"]
        ssl_kwargs["ssl_keyfile"] = os.environ.get("SSL_KEYFILE")

    ui.run(
        title="Newsletter Assistant",
        host=os.environ.get("APP_HOST", "127.0.0.1"),
        port=8080,
        storage_secret=settings.storage_secret or "change-me-set-STORAGE_SECRET",
        favicon="📰",
        dark=None,  # follows browser preference
        reload=_local,
        uvicorn_reload_dirs=str(os.path.dirname(os.path.abspath(__file__)))
        if _local
        else None,
        **ssl_kwargs,
    )
