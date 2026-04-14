# core/claude_cli.py
# Shared helpers for invoking the Claude Code CLI (`claude -p`).
#
# Currently used by the frontend research panel (run_claude_streaming).
# run_claude (non-streaming) is kept for future use (e.g. voice agent).
# These helpers are pure subprocess management with no livekit or
# agent dependencies.

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess

logger = logging.getLogger(__name__)

# Timeout for the Claude CLI subprocess (seconds).
# Configurable per-call via the timeout parameter.
DEFAULT_TIMEOUT = 600

# Maximum characters allowed in input. Callers can override via max_length param.
MAX_INPUT_LENGTH = 10_000

# Base read-only tools always granted to the CLI.
BASE_TOOLS = ["Read", "Glob", "Grep"]
WEB_TOOLS = ["WebSearch", "WebFetch"]

# Explicitly denied tools for defense in depth.
DENIED_TOOLS = ["Bash", "Write", "Edit"]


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


# --------------- pre-flight checks ---------------


def check_cli_available() -> bool:
    """Check if the Claude CLI binary is on PATH.

    Returns True if available, False otherwise.
    """
    if not shutil.which("claude"):
        logger.warning("claude CLI not found in PATH")
        return False
    return True


def check_cli_auth() -> dict | None:
    """Check Claude CLI subscription auth status.

    Returns the auth info dict if logged in, None if not logged in
    or if the check fails (timeout, parse error, etc.).
    """
    try:
        result = subprocess.run(
            ["claude", "auth", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        info = json.loads(result.stdout)
        if info.get("loggedIn", False):
            logger.debug("claude_cli: auth OK")
            return info
        logger.warning(
            "claude_cli: not logged in. "
            "Run `uv run poe refresh-creds` locally to authenticate."
        )
        return None
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
        logger.warning("claude_cli: auth check failed — %s", exc)
        return None


# --------------- subprocess (non-streaming) ---------------
# NOTE: run_claude is not currently called — the research panel uses
# run_claude_streaming exclusively. Kept for future use (e.g. one-shot
# voice agent deep_think tool, batch scripts).


async def run_claude(
    prompt: str,
    *,
    allowed_tools: list[str] | None = None,
    denied_tools: list[str] | None = None,
    resume_session: str | None = None,
    persist_session: bool = False,
    system_prompt: str | None = None,
    permission_mode: str | None = None,
    add_dirs: list[str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Run ``claude -p`` with JSON output and return the parsed response.

    Args:
        prompt: The prompt to send to Claude.
        allowed_tools: Tools Claude can use. Defaults to BASE_TOOLS.
        denied_tools: Tools explicitly denied. Defaults to DENIED_TOOLS.
        resume_session: Session ID to resume (for multi-turn conversations).
        persist_session: If True, keeps the session on disk for later --resume.
            Required for multi-turn conversations. Defaults to False (one-shot).
        system_prompt: Additional system prompt to append.
        permission_mode: Permission mode (e.g. "acceptEdits", "default").
        add_dirs: Additional directories Claude can access (maps to --add-dir).
        timeout: Maximum seconds to wait. Defaults to DEFAULT_TIMEOUT.

    Returns:
        Parsed JSON dict with ``result``, ``session_id``, ``duration_ms``,
        ``total_cost_usd``, ``usage``, etc.

    Raises:
        asyncio.TimeoutError: If the subprocess exceeds the timeout.
        RuntimeError: If the subprocess exits with non-zero code.
    """
    if allowed_tools is None:
        allowed_tools = list(BASE_TOOLS)
    if denied_tools is None:
        denied_tools = list(DENIED_TOOLS)

    cmd = [
        "claude",
        "-p",
        "-",  # read prompt from stdin
        "--output-format",
        "json",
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

    logger.info("claude_cli: started — pid=%d cwd=%s", proc.pid, os.getcwd())

    async def _heartbeat() -> None:
        elapsed = 0
        while True:
            await asyncio.sleep(15)
            elapsed += 15
            if proc.returncode is not None:
                return
            logger.info("claude_cli: alive — pid=%d elapsed=%ds", proc.pid, elapsed)

    heartbeat_task = asyncio.create_task(_heartbeat())

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(input=prompt.encode()), timeout=timeout
        )
    except asyncio.CancelledError:
        logger.warning("claude_cli: cancelled — killing pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise
    except asyncio.TimeoutError:
        logger.error("claude_cli: timed out — pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass

    if proc.returncode != 0:
        stderr_snippet = stderr_bytes.decode()[:300].strip()
        logger.error(
            "claude_cli: failed — pid=%d exit=%d stderr=%s",
            proc.pid,
            proc.returncode,
            stderr_snippet,
        )
        raise RuntimeError(
            f"Claude CLI exited with code {proc.returncode}: {stderr_snippet}"
        )

    try:
        response = json.loads(stdout_bytes.decode())
    except json.JSONDecodeError:
        logger.warning("claude_cli: non-JSON stdout, using raw text")
        response = {"result": stdout_bytes.decode().strip()}

    duration = response.get("duration_ms", 0)
    cost = response.get("total_cost_usd", 0)
    usage = response.get("usage", {})
    result_text = str(response.get("result", ""))
    input_tokens = (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0)
    )
    logger.info(
        "claude_cli: finished — pid=%d duration=%dms cost=$%.4f "
        "input=%d output=%d result=%d chars/%d words",
        proc.pid,
        duration,
        cost,
        input_tokens,
        usage.get("output_tokens", 0),
        len(result_text),
        len(result_text.split()),
    )

    return response


# --------------- streaming ---------------


async def run_claude_streaming(
    prompt: str,
    *,
    allowed_tools: list[str] | None = None,
    denied_tools: list[str] | None = None,
    resume_session: str | None = None,
    persist_session: bool = False,
    system_prompt: str | None = None,
    permission_mode: str | None = None,
    add_dirs: list[str] | None = None,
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
        allowed_tools = list(BASE_TOOLS)
    if denied_tools is None:
        denied_tools = list(DENIED_TOOLS)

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

    # Send prompt via stdin and close
    assert proc.stdin is not None
    proc.stdin.write(prompt.encode())
    await proc.stdin.drain()
    proc.stdin.close()

    assert proc.stdout is not None
    try:
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
            except asyncio.TimeoutError:
                logger.error("claude_cli: stream timed out — pid=%d", proc.pid)
                proc.kill()
                await proc.wait()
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
            # Attach proc reference so callers can cancel
            event["_proc"] = proc
            yield event
    except asyncio.CancelledError:
        logger.warning("claude_cli: stream cancelled — killing pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise
    finally:
        # Ensure process is cleaned up
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        logger.info(
            "claude_cli: stream ended — pid=%d exit=%s",
            proc.pid,
            proc.returncode,
        )
