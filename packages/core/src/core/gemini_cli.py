# core/gemini_cli.py
# Shared helpers for invoking the Gemini CLI (`gemini -p`).
#
# Used by the frontend research panel as an alternative to Claude CLI.
# Gemini CLI uses different flags, auth, and event format — kept in a
# separate module to avoid polluting claude_cli.py.

import asyncio
import json
import logging
import os
import shutil
import tempfile

logger = logging.getLogger(__name__)

# Timeout for the Gemini CLI subprocess (seconds).
DEFAULT_TIMEOUT = 600


# --------------- pre-flight checks ---------------


def check_gemini_available() -> bool:
    """Check if the Gemini CLI binary is on PATH."""
    if not shutil.which("gemini"):
        logger.warning("gemini CLI not found in PATH")
        return False
    return True


# --------------- streaming ---------------


async def run_gemini_streaming(
    prompt: str,
    *,
    resume_session: str | None = None,
    system_prompt: str | None = None,
    include_dirs: list[str] | None = None,
    policy_file: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Stream events from ``gemini -p --output-format stream-json``.

    Yields parsed JSON event dicts as they arrive. Key event types:

    - ``{"type": "init", ...}`` — session started
    - ``{"type": "message", "role": "model", "content": ...}`` — model text
    - ``{"type": "message", "role": "tool", ...}`` — tool use/result
    - ``{"type": "result", "response": "...", "session_id": "..."}`` — final result

    The subprocess can be cancelled via the proc reference attached to each event.
    """
    cmd = [
        "gemini",
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--approval-mode",
        "yolo",
    ]

    if policy_file:
        cmd.extend(["--policy", policy_file])

    if include_dirs:
        for d in include_dirs:
            cmd.extend(["--include-directories", d])

    if resume_session:
        cmd.extend(["--resume", resume_session])

    # System prompt via GEMINI_SYSTEM_MD env var (temp file with prompt text)
    env = os.environ.copy()
    tmp_file = None
    if system_prompt:
        tmp_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", prefix="gemini_sys_", delete=False
        )
        tmp_file.write(system_prompt)
        tmp_file.close()
        env["GEMINI_SYSTEM_MD"] = tmp_file.name

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )

    logger.info("gemini_cli: stream started — pid=%d cwd=%s", proc.pid, os.getcwd())

    assert proc.stdout is not None
    try:
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
            except asyncio.TimeoutError:
                logger.error("gemini_cli: stream timed out — pid=%d", proc.pid)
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
                logger.debug("gemini_cli: non-JSON line: %s", line_str[:100])
                continue
            # Attach proc reference so callers can cancel
            event["_proc"] = proc
            yield event
    except asyncio.CancelledError:
        logger.warning("gemini_cli: stream cancelled — killing pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise
    finally:
        # Ensure process is cleaned up
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        # Log stderr on non-zero exit
        if proc.returncode and proc.returncode != 0 and proc.stderr:
            stderr = await proc.stderr.read()
            if stderr:
                logger.error("gemini_cli: stderr — %s", stderr.decode()[:500].strip())
        # Clean up temp system prompt file
        if tmp_file:
            try:
                os.unlink(tmp_file.name)
            except OSError:
                pass
        logger.info(
            "gemini_cli: stream ended — pid=%d exit=%s",
            proc.pid,
            proc.returncode,
        )
