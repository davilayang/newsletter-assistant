# src/core/gmail/client.py
# Set up connection to Gmail API

import logging

from typing import Any, Final

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from core.config import settings

logger = logging.getLogger(__name__)


# Minimum scopes for Gmail read + send
# https://developers.google.com/workspace/gmail/api/auth/scopes
SCOPES: Final[tuple[str, ...]] = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
)


def authenticate(interactive: bool = True) -> Credentials:
    """Load or obtain Gmail OAuth credentials.

    Args:
        interactive: If True, opens a browser for re-auth when needed.
                     If False, raises an error instead (safe for agent sessions).
    """
    # TODO (next PR): two adjacent auth-lifecycle hardenings —
    #   1. Refresh-race: every public op in `gmail.ops` calls
    #      `get_gmail_service()`, which calls this. Two concurrent callers
    #      can both see an expired token, both refresh, and the second
    #      write to `token.json` can clobber a newer token. Cache the
    #      built service (module-level singleton with expiry, or lock
    #      around refresh).
    #   2. Corrupt token file: `Credentials.from_authorized_user_file`
    #      raises ValueError / KeyError / JSONDecodeError on a malformed
    #      `token.json` and the exception currently propagates as an
    #      unhandled crash. Wrap with try/except → log + unlink the
    #      corrupt file + fall through to re-auth.
    token_file = settings.paths.gmail_token_json
    credentials_file = settings.paths.gmail_credentials_json
    creds: Credentials | None = None

    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
        if creds.expired:
            logger.info(
                "Gmail OAuth token expired (refresh_token=%s)",
                bool(creds.refresh_token),
            )

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError:
                logger.warning("Gmail refresh token invalid.")
                token_file.unlink(missing_ok=True)
                creds = None

        if not creds or not creds.valid:
            if not interactive:
                raise RuntimeError(
                    "Gmail credentials are missing or expired. "
                    "Run `uv run poe refresh-creds` locally to re-authenticate."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(credentials_file), SCOPES
            )
            creds = flow.run_local_server(port=0)  # type: ignore[assignment]

        with token_file.open("w") as f:
            f.write(creds.to_json())  # type: ignore[union-attr]

    return creds  # type: ignore[return-value]


def get_gmail_service(interactive: bool = True) -> Any:
    """Build and return an authenticated Gmail API service client.

    Returns a `googleapiclient.discovery.Resource`; the google-api-python-client
    library doesn't ship type stubs so the annotation is `Any`.
    """
    creds = authenticate(interactive=interactive)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


if __name__ == "__main__":
    # Run this directly to (re-)authenticate before starting the agent:
    #   uv run python -m core.gmail.client
    authenticate(interactive=True)
    print("Gmail authentication successful. token.json updated.")
