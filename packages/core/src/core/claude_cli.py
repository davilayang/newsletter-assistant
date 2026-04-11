# core/claude_cli.py
# Shared helpers for invoking the Claude Code CLI (`claude -p`).
#
# Used by both the voice agent (deep_think tool) and the frontend
# (research panel). These helpers are pure subprocess management
# with no livekit or agent dependencies.

import asyncio
import json
import logging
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
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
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


# --------------- subprocess ---------------


async def run_claude(
    prompt: str,
    *,
    allowed_tools: list[str] | None = None,
    denied_tools: list[str] | None = None,
    resume_session: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Run ``claude -p`` with JSON output and return the parsed response.

    Args:
        prompt: The prompt to send to Claude.
        allowed_tools: Tools Claude can use. Defaults to BASE_TOOLS.
        denied_tools: Tools explicitly denied. Defaults to DENIED_TOOLS.
        resume_session: Session ID to resume (for multi-turn conversations).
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
        prompt,
        "--output-format",
        "json",
        "--allowedTools",
        ",".join(allowed_tools),
        "--disallowedTools",
        ",".join(denied_tools),
        "--mcp-config",
        '{"mcpServers":{}}',
    ]

    if resume_session:
        cmd.extend(["--resume", resume_session])
    else:
        cmd.append("--no-session-persistence")

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    logger.info("claude_cli: started — pid=%d", proc.pid)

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
            proc.communicate(), timeout=timeout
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


# --------------- context file ---------------


def write_article_context(
    title: str, url: str, content: str, context_dir: str = "data/research_context"
) -> str:
    """Write article context to a file for Claude CLI to read.

    Uses atomic write (write to temp then os.replace) to avoid
    partial reads by concurrent Claude processes.

    Returns the path to the context file.
    """
    import os
    import tempfile

    from pathlib import Path

    target_dir = Path(context_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "current_article.md"

    text = f"# {title}\n{url}\n\n{content}"

    fd, tmp = tempfile.mkstemp(dir=target_dir, suffix=".md")
    try:
        os.write(fd, text.encode())
        os.close(fd)
        os.replace(tmp, target)
    except Exception:
        os.close(fd)
        os.unlink(tmp)
        raise

    logger.info("claude_cli: wrote article context to %s (%d chars)", target, len(text))
    return str(target)


# --------------- truncation ---------------


def truncate_to_word_boundary(text: str, max_chars: int) -> str:
    """Truncate text at a word boundary with a natural ending."""
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    for sep in (". ", "! ", "? "):
        idx = truncated.rfind(sep)
        if idx > max_chars // 2:
            return truncated[: idx + 1]
    space_idx = truncated.rfind(" ")
    if space_idx > max_chars // 2:
        return truncated[:space_idx] + ". That's the key points so far."
    return truncated + ". That's the key points so far."
