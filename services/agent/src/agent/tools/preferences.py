# tools/preferences.py
# User preference persistence tool.

import asyncio
import logging

from knowledge.session_store import add_preference as _add_preference
from livekit.agents import RunContext, function_tool

logger = logging.getLogger(__name__)


@function_tool()
async def set_preference(context: RunContext, instruction: str) -> str:
    """Persist a standing user instruction for future conversations.
    Trigger when the user expresses an ongoing preference or rule.
    Write a concise and clear sentence the assistant can follow.

    Args:
        instruction: User-stated preference to persist.
    """

    logger.info("set_preference: %s", instruction)

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        lambda: _add_preference(instruction),
    )
    logger.info("set_preference: saved")
    return f"Preference saved: {instruction}"
