# core/claude_cli.py
# Shared helpers for invoking the Claude Code CLI (`claude -p`).
#
# Used by the frontend research panel via `run_claude_streaming`. Pure
# subprocess management — no livekit or agent dependencies.

import asyncio
import json
import logging
import os
import re

from collections.abc import Sequence
from typing import Final

logger = logging.getLogger(__name__)

# Timeout for the Claude CLI subprocess (seconds).
# Configurable per-call via the timeout parameter.
DEFAULT_TIMEOUT: Final[int] = 600

# Maximum characters allowed in input. Callers can override via max_length param.
MAX_INPUT_LENGTH: Final[int] = 10_000

# Base read-only tools always granted to the CLI.
BASE_TOOLS: Final[tuple[str, ...]] = ("Read", "Glob", "Grep")
WEB_TOOLS: Final[tuple[str, ...]] = ("WebSearch", "WebFetch")

# Explicitly denied tools for defense in depth.
DENIED_TOOLS: Final[tuple[str, ...]] = ("Bash", "Write", "Edit")


# --------------- input sanitisation ---------------


def sanitise_input(text: str, max_length: int = MAX_INPUT_LENGTH) -> str:
    """Sanitise user/LLM-provided input for the Claude CLI.

    Strips control characters (keeping newlines and tabs) and enforces
    a length limit.
    """
    # Strip ASCII control chars + Unicode bidirectional overrides (prompt injection vector)
    cleaned = re.sub(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", text
    )
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
        logger.warning("claude_cli: input truncated to %d chars", max_length)
    return cleaned


# --------------- streaming ---------------


async def run_claude_streaming(
    prompt: str,
    *,
    allowed_tools: Sequence[str] | None = None,
    denied_tools: Sequence[str] | None = None,
    resume_session: str | None = None,
    persist_session: bool = False,
    system_prompt: str | None = None,
    permission_mode: str | None = None,
    add_dirs: Sequence[str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Stream events from ``claude -p --output-format stream-json --verbose``.

    Yields parsed JSON event dicts as they arrive. Key event types:

    - ``{"type": "system", "subtype": "init", ...}`` — session started
    - ``{"type": "assistant", "message": {"content": [...]}}`` — tool_use or text
    - ``{"type": "tool", "content": ...}`` — tool result
    - ``{"type": "result", "result": "...", "session_id": "..."}`` — final result

    The subprocess can be cancelled via the returned proc reference stored
    on the generator as ``.proc`` after the first yield.

    Raises:
        RuntimeError: If the subprocess exits with non-zero code before any events.
    """
    if allowed_tools is None:
        allowed_tools = BASE_TOOLS
    if denied_tools is None:
        denied_tools = DENIED_TOOLS

    cmd = [
        "claude",
        "-p",
        "-",  # read prompt from stdin
        "--output-format",
        "stream-json",
        "--verbose",
        "--allowedTools",
        ",".join(allowed_tools),
        "--disallowedTools",
        ",".join(denied_tools),
        "--mcp-config",
        '{"mcpServers":{}}',
    ]

    if system_prompt:
        cmd.extend(["--append-system-prompt", system_prompt])
    if permission_mode:
        cmd.extend(["--permission-mode", permission_mode])
    if add_dirs:
        for d in add_dirs:
            cmd.extend(["--add-dir", d])
    if resume_session:
        cmd.extend(["--resume", resume_session])
    elif not persist_session:
        cmd.append("--no-session-persistence")

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    logger.info("claude_cli: stream started — pid=%d cwd=%s", proc.pid, os.getcwd())

    if proc.stdin is None:
        raise RuntimeError("claude_cli: subprocess has no stdin pipe")
    try:
        proc.stdin.write(prompt.encode())
        await proc.stdin.drain()
        proc.stdin.close()
    except (BrokenPipeError, ConnectionResetError) as exc:
        proc.kill()
        try:
            await asyncio.shield(proc.wait())
        except asyncio.CancelledError:
            pass
        raise RuntimeError(
            f"claude_cli: subprocess exited before stdin write completed "
            f"(pid={proc.pid}, returncode={proc.returncode})"
        ) from exc

    if proc.stdout is None:
        raise RuntimeError("claude_cli: subprocess has no stdout pipe")
    try:
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
            except asyncio.TimeoutError:
                logger.error("claude_cli: stream timed out — pid=%d", proc.pid)
                proc.kill()
                try:
                    await asyncio.shield(proc.wait())
                except asyncio.CancelledError:
                    pass
                raise asyncio.TimeoutError(
                    f"No output for {timeout}s — pid={proc.pid}"
                ) from None
            if not line:
                break  # EOF
            line_str = line.decode().strip()
            if not line_str:
                continue
            try:
                event = json.loads(line_str)
            except json.JSONDecodeError:
                logger.debug("claude_cli: non-JSON line: %s", line_str[:100])
                continue
            # _proc is non-JSON-serialisable; callers must strip before serialising.
            event["_proc"] = proc
            yield event
    except asyncio.CancelledError:
        logger.warning("claude_cli: stream cancelled — killing pid=%d", proc.pid)
        proc.kill()
        try:
            await asyncio.shield(proc.wait())
        except asyncio.CancelledError:
            pass
        raise
    finally:
        if proc.returncode is None:
            proc.kill()
            try:
                await asyncio.shield(proc.wait())
            except asyncio.CancelledError:
                pass
        logger.info(
            "claude_cli: stream ended — pid=%d exit=%s",
            proc.pid,
            proc.returncode,
        )
