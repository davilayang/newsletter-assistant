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
import tempfile

logger = logging.getLogger(__name__)

# Timeout for the Gemini CLI subprocess (seconds).
DEFAULT_TIMEOUT = 600


# --------------- policy engine ---------------

# Gemini built-in tool names — always denied in research context.
DENIED_TOOLS_ALWAYS = ["run_shell_command", "replace"]
# Web tools — denied unless web research is explicitly enabled.
WEB_TOOLS = ["google_web_search", "web_fetch"]


def build_policy_file(*, web_research: bool = False) -> str:
    """Generate a Gemini policy TOML temp file and return its absolute path.

    Always denies shell and edit tools. Denies web tools unless
    *web_research* is True. The caller should clean up the file after use.
    """
    denied = list(DENIED_TOOLS_ALWAYS)
    if not web_research:
        denied.extend(WEB_TOOLS)

    rules = []
    for tool in denied:
        rules.append(
            f'[[rule]]\ntoolName = "{tool}"\ndecision = "deny"\npriority = 100'
        )

    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".toml", prefix="gemini_policy_", delete=False
    )
    tmp.write("\n\n".join(rules) + "\n")
    tmp.close()
    return tmp.name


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

    # System prompt via GEMINI_SYSTEM_MD env var (temp file with prompt text).
    # The temp file is created INSIDE the outer try block below so that if
    # `create_subprocess_exec` raises (missing binary, fork failure, etc.) the
    # `finally` arm still runs and unlinks it — otherwise the file leaks.
    env = os.environ.copy()
    tmp_file: tempfile._TemporaryFileWrapper | None = None  # type: ignore[type-arg]
    proc: asyncio.subprocess.Process | None = None

    try:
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

        if proc.stdout is None:
            raise RuntimeError("gemini_cli: subprocess has no stdout pipe")

        while True:
            try:
                # Per-line idle timeout (detect dead/stuck process). NOT a
                # total-session timeout — see claude_cli.py for the matching
                # rationale.
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
            except asyncio.TimeoutError:
                logger.error("gemini_cli: stream timed out — pid=%d", proc.pid)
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
            # `_proc` is intentionally NON-JSON-SERIALISABLE so callers have a
            # handle to cancel the subprocess. Any caller that serialises this
            # dict MUST strip the `_proc` key first.
            event["_proc"] = proc
            yield event
    except asyncio.CancelledError:
        if proc is not None:
            logger.warning("gemini_cli: stream cancelled — killing pid=%d", proc.pid)
        raise
    finally:
        # Process cleanup — runs even if `create_subprocess_exec` raised
        # before `proc` was assigned. Shielding the wait protects against
        # nested cancellation (parent task group cancels the cleanup itself).
        if proc is not None and proc.returncode is None:
            proc.kill()
            try:
                await asyncio.shield(proc.wait())
            except asyncio.CancelledError:
                pass
        # Stderr drain on non-zero exit, bounded so a large stderr buffer
        # can't block shutdown indefinitely.
        if (
            proc is not None
            and proc.returncode
            and proc.returncode != 0
            and proc.stderr is not None
        ):
            try:
                stderr = await asyncio.wait_for(proc.stderr.read(), timeout=5.0)
                if stderr:
                    logger.error(
                        "gemini_cli: stderr — %s", stderr.decode()[:500].strip()
                    )
            except asyncio.TimeoutError:
                logger.warning("gemini_cli: stderr drain timed out")
        # Temp-file cleanup. Logs at debug so leaked files are observable
        # instead of silently swallowed.
        for path in filter(
            None, [tmp_file.name if tmp_file is not None else None, policy_file]
        ):
            try:
                os.unlink(path)
            except OSError as exc:
                logger.debug(
                    "gemini_cli: temp file cleanup failed for %s: %s", path, exc
                )
        if proc is not None:
            logger.info(
                "gemini_cli: stream ended — pid=%d exit=%s",
                proc.pid,
                proc.returncode,
            )
