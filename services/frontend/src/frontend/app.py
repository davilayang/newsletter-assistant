# src/frontend/app.py
# NiceGUI entrypoint — importing routes and page registers their decorators.

import hmac
import logging
import os

from string import Template
from typing import Any

from core.config import settings
from nicegui import app, ui
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

_local = not os.environ.get("APP_HOST")
logging.basicConfig(
    level=logging.DEBUG if _local else logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)

log = logging.getLogger(__name__)

# ── Security: authentication middleware ────────────────────────────────────────
# When FRONTEND_AUTH_TOKEN is set, all routes require a valid `auth_token` cookie.
# A minimal /login page lets the user enter the token to set the cookie.
# When the env var is empty (local dev), auth is bypassed entirely.

_AUTH_COOKIE = "auth_token"
_PUBLIC_PATHS = {"/login", "/favicon.ico"}

_LOGIN_TMPL = Template(
    """\
<!DOCTYPE html>
<html><head><title>Login — Newsletter Assistant</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body { font-family: system-ui, sans-serif; display: flex; justify-content: center;
         align-items: center; min-height: 100vh; margin: 0; background: #f5f5f5; }
  .card { background: #fff; padding: 2rem; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,.1);
          max-width: 360px; width: 100%; }
  h2 { margin: 0 0 1rem; font-size: 1.25rem; }
  input { width: 100%; padding: 8px; margin-bottom: 1rem; border: 1px solid #ccc;
          border-radius: 4px; box-sizing: border-box; }
  button { width: 100%; padding: 10px; background: #264653; color: #fff; border: none;
           border-radius: 4px; cursor: pointer; font-size: 1rem; }
  button:hover { background: #1d3640; }
  .error { color: #e07a5f; font-size: 0.85rem; margin-bottom: 0.5rem; }
</style></head>
<body><div class="card">
  <h2>Newsletter Assistant</h2>
  $error
  <form method="POST" action="/login">
    <input type="password" name="token" placeholder="Access token" required autofocus>
    <button type="submit">Sign in</button>
  </form>
</div></body></html>
"""
)


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[override]
        token = settings.frontend_auth_token
        if not token:
            return await call_next(request)

        path = request.url.path

        # Allow public paths and NiceGUI's internal socket endpoint
        if path in _PUBLIC_PATHS or path.startswith("/_nicegui"):
            return await call_next(request)

        cookie = request.cookies.get(_AUTH_COOKIE, "")
        if hmac.compare_digest(cookie, token):
            return await call_next(request)

        log.warning(
            "Unauthenticated request: %s %s from %s",
            request.method,
            path,
            request.client.host if request.client else "unknown",
        )
        return RedirectResponse("/login", status_code=303)


# ── Security: response headers middleware ──────────────────────────────────────

_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "microphone=(self)",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[override]
        response = await call_next(request)
        for key, value in _SECURITY_HEADERS.items():
            response.headers[key] = value
        return response


# Register middlewares (outermost = first to run)
app.add_middleware(AuthMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


# ── Login routes ───────────────────────────────────────────────────────────────


@app.get("/login", response_model=None)
async def login_page() -> HTMLResponse:
    return HTMLResponse(_LOGIN_TMPL.substitute(error=""))


@app.post("/login", response_model=None)
async def login_submit(request: Request) -> Response:
    form = await request.form()
    submitted = form.get("token", "")
    expected = settings.frontend_auth_token

    if expected and hmac.compare_digest(str(submitted), expected):
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            _AUTH_COOKIE,
            expected,
            httponly=True,
            secure=not _local,
            samesite="lax",
            max_age=30 * 24 * 3600,  # 30 days
        )
        return response

    log.warning(
        "Failed login attempt from %s",
        request.client.host if request.client else "unknown",
    )
    return HTMLResponse(
        _LOGIN_TMPL.substitute(error='<p class="error">Invalid token.</p>'),
        status_code=403,
    )


from frontend import page, routes  # noqa: F401, E402 — imported to register decorators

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
        uvicorn_reload_dirs="./services/frontend",
        **ssl_kwargs,
    )
