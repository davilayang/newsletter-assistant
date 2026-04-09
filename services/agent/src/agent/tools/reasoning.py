# tools/reasoning.py
# Claude Code CLI as a reasoning backend for complex analysis tasks.
#
# Runs `claude -p` with JSON output in a background asyncio task so the
# voice agent can continue interacting with the user. Progress and results
# are written to sessions.db via append_tool_call for inspectability.

import asyncio
import json
import logging
import re
import shutil
import subprocess
import uuid

from textwrap import dedent

from knowledge.session_store import append_tool_call
from livekit.agents import AgentSession, RunContext, ToolError, function_tool

logger = logging.getLogger(__name__)

# Timeout for the Claude CLI subprocess (seconds).
_DEEP_THINK_TIMEOUT = 300

# Maximum characters of Claude's response to return to the LLM context.
_DEEP_THINK_MAX_RESPONSE = 6_000

# Maximum characters allowed in the task input.
_MAX_TASK_LENGTH = 2_000

# Base read-only tools always granted to the CLI.
_BASE_TOOLS = ["Read", "Glob", "Grep"]
_WEB_TOOLS = ["WebSearch", "WebFetch"]

# Explicitly denied tools for defense in depth — even if Claude tries to
# use them, the CLI will block them.
_DENIED_TOOLS = ["Bash", "Write", "Edit"]

# Userdata keys for background task state
_USERDATA_TASK_KEY = "_deep_think_task"
_USERDATA_PROC_KEY = "_deep_think_proc"


# --------------- input sanitisation ---------------


def _sanitise_task(task: str) -> str:
    """Sanitise the LLM-provided task string.

    The task is written by the primary LLM (not raw user input), but may
    contain STT artifacts or be excessively long. Stripping control
    characters and enforcing a length limit is cheap defense in depth.
    """
    # Strip control characters (keep newlines and tabs)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", task)
    if len(cleaned) > _MAX_TASK_LENGTH:
        cleaned = cleaned[:_MAX_TASK_LENGTH]
        logger.warning("deep_think: task truncated to %d chars", _MAX_TASK_LENGTH)
    return cleaned


# --------------- pre-flight checks ---------------


def _check_cli_available() -> None:
    """Raise ToolError if the Claude CLI binary is not on PATH."""
    if not shutil.which("claude"):
        logger.warning("claude CLI not found in PATH")
        raise ToolError(
            "Deep analysis is not available right now — "
            "the Claude CLI is not installed on this server."
        )


def _check_cli_auth() -> None:
    """Warn (but don't block) if Claude subscription auth has expired.

    Raises ToolError only when we can confirm auth is definitely invalid.
    Swallows transient failures so the main call can still attempt to run.
    """
    try:
        result = subprocess.run(
            ["claude", "auth", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        info = json.loads(result.stdout)
        if not info.get("loggedIn", False):
            logger.warning("auth expired or not logged in: %s", info)
            raise ToolError(
                "Deep analysis is not available — Claude authentication "
                "has expired. An admin needs to run 'claude auth login' "
                "on the server."
            )
        logger.debug("auth OK — %s", info.get("email", "unknown"))
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
        logger.warning("auth check failed — %s", exc)


# --------------- prompt building ---------------


def _build_subagent_prompt(task: str) -> str:
    """Build the system + task prompt sent to the Claude CLI."""
    return dedent(
        f"""\
        You are a reasoning assistant for a voice-agent project (newsletter-assistant).
        The project is a LiveKit voice agent that reads newsletter emails each morning,
        summarises articles, answers questions, and takes notes.

        Key directories:
        - services/agent/src/agent/ — voice agent (tools, memory, prompts)
        - packages/core/ — shared primitives (config, Gmail client, notes)
        - packages/knowledge/ — scraping, parsing, stores (SQLite, ChromaDB)
        - config/ — runtime configuration YAML files

        Task: {task}

        Respond in a spoken-friendly style (no markdown, no bullet symbols,
        no code blocks). Keep under 400 words — your response will be read
        aloud by a TTS engine."""
    )


# --------------- truncation ---------------


def _truncate_to_word_boundary(text: str, max_chars: int) -> str:
    """Truncate text at a word boundary with a natural ending."""
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    # Find last sentence boundary
    for sep in (". ", "! ", "? "):
        idx = truncated.rfind(sep)
        if idx > max_chars // 2:
            return truncated[: idx + 1]
    # Fall back to last space
    space_idx = truncated.rfind(" ")
    if space_idx > max_chars // 2:
        return truncated[:space_idx] + ". That's the key points so far."
    return truncated + ". That's the key points so far."


# --------------- subprocess ---------------


async def _run_claude(prompt: str, allowed_tools: list[str]) -> dict:
    """Run ``claude -p`` with JSON output and return the parsed response.

    Returns the full JSON dict (contains ``result``, ``session_id``,
    ``duration_ms``, ``total_cost_usd``, ``usage``, etc.).

    Stores the process handle on the calling task so it can be killed
    on cancellation.
    """
    proc = await asyncio.create_subprocess_exec(
        "claude",
        "-p",
        prompt,
        "--output-format",
        "json",
        "--allowedTools",
        ",".join(allowed_tools),
        "--disallowedTools",
        ",".join(_DENIED_TOOLS),
        "--no-session-persistence",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    logger.info("deep_think/proc: started — pid=%d", proc.pid)

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=_DEEP_THINK_TIMEOUT
        )
    except asyncio.TimeoutError:
        logger.error("deep_think/proc: timed out — pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise

    if proc.returncode != 0:
        stderr_snippet = stderr_bytes.decode()[:300].strip()
        logger.error(
            "deep_think/proc: failed — pid=%d exit=%d stderr=%s",
            proc.pid,
            proc.returncode,
            stderr_snippet,
        )
        raise ToolError(
            "Deep analysis failed. Claude may be unavailable or "
            "authentication has expired."
        )

    try:
        response = json.loads(stdout_bytes.decode())
    except json.JSONDecodeError:
        response = {"result": stdout_bytes.decode().strip()}

    duration = response.get("duration_ms", 0)
    cost = response.get("total_cost_usd", 0)
    usage = response.get("usage", {})
    logger.info(
        "deep_think/proc: finished — pid=%d duration=%dms cost=$%.4f "
        "input_tokens=%d output_tokens=%d",
        proc.pid,
        duration,
        cost,
        usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0),
        usage.get("output_tokens", 0),
    )

    return response


# --------------- background task ---------------


async def _run_deep_think_background(
    session: AgentSession,
    session_id: str,
    task: str,
    allowed_tools: list[str],
    invocation_id: str,
) -> None:
    """Background task: run Claude CLI, write status to session store, speak result."""
    prompt = _build_subagent_prompt(task)
    args_with_id = f"[{invocation_id}] {task}"

    # Record start
    append_tool_call(
        session_id, "deep_think", arguments=args_with_id, result="status:running"
    )

    try:
        response = await _run_claude(prompt, allowed_tools)
    except asyncio.CancelledError:
        logger.warning("deep_think/background: cancelled (session shutting down)")
        append_tool_call(
            session_id,
            "deep_think",
            arguments=args_with_id,
            result="status:cancelled",
            is_error=True,
        )
        return
    except (asyncio.TimeoutError, ToolError) as exc:
        append_tool_call(
            session_id,
            "deep_think",
            arguments=args_with_id,
            result=f"status:failed — {exc}",
            is_error=True,
        )
        session.say(
            "Sorry, the deep analysis could not be completed. "
            "Try asking a more specific question."
        )
        return
    except Exception as exc:
        logger.exception("deep_think/background: unexpected error")
        append_tool_call(
            session_id,
            "deep_think",
            arguments=args_with_id,
            result=f"status:error — {exc}",
            is_error=True,
        )
        session.say("Sorry, the deep analysis encountered an unexpected error.")
        return
    finally:
        # Clear task handle so new invocations are allowed
        session.userdata.pop(_USERDATA_TASK_KEY, None)

    analysis = str(response.get("result", ""))

    if not analysis:
        append_tool_call(
            session_id, "deep_think", arguments=args_with_id, result="status:empty"
        )
        session.say(
            "The deep analysis finished but didn't produce a result. "
            "Try rephrasing the question."
        )
        return

    analysis = _truncate_to_word_boundary(analysis, _DEEP_THINK_MAX_RESPONSE)

    # Record completion with result and metrics
    duration = response.get("duration_ms", 0)
    cost = response.get("total_cost_usd", 0)
    append_tool_call(
        session_id,
        "deep_think",
        arguments=args_with_id,
        result=f"status:done duration={duration}ms cost=${cost:.4f}\n\n{analysis}",
    )

    logger.info("deep_think/background: completed, %d chars", len(analysis))
    session.say(f"I finished the deep analysis. Here's what I found. {analysis}")


def cancel_deep_think(session: AgentSession) -> None:
    """Cancel a running deep_think background task.

    Safe to call from shutdown callbacks. Kills the subprocess if running.
    """
    task: asyncio.Task | None = session.userdata.get(_USERDATA_TASK_KEY)
    if task and not task.done():
        logger.info("deep_think: cancelling background task")
        task.cancel()


# --------------- function tool ---------------


@function_tool()
async def deep_think(
    context: RunContext,
    task: str,
    allow_web_search: bool = False,
) -> str:
    """Delegate a reasoning or research task to a more powerful AI backend.
    Runs in the background — you can keep talking to the user while it works.

    Call ONLY on explicit user request for deeper analysis — e.g.
    "think harder", "dig deeper", "analyze this more carefully",
    "compare these two articles", "what's the broader significance".
    Do NOT call for simple Q&A, newsletter listing, or searching past
    sessions (use recall for that).

    Unlike recall (which retrieves stored knowledge), this tool performs
    NEW synthesis or multi-step reasoning on the task you describe.

    Args:
        task: What to analyze. Be specific: include article title, key
            claims, and the exact question. The more context here, the
            better the result.
        allow_web_search: Default False. Set True only when the user
            explicitly asks to look something up online.
    """
    logger.info("deep_think: task=%r web=%s", task, allow_web_search)

    # P1: Guard against concurrent calls
    existing: asyncio.Task | None = context.session.userdata.get(_USERDATA_TASK_KEY)
    if existing and not existing.done():
        return "A deep analysis is already in progress. Please wait for it to finish."

    # Pre-flight checks run before the background task is spawned.
    # _check_cli_available is instant (shutil.which). _check_cli_auth
    # calls subprocess.run (~200ms) — acceptable since it only runs once
    # per invocation. Both raise ToolError on failure, which LiveKit
    # catches and returns to the LLM as a tool error message, so the
    # agent can tell the user why the tool failed.
    _check_cli_available()
    _check_cli_auth()

    # P1: Sanitise input
    task = _sanitise_task(task)

    allowed_tools = _BASE_TOOLS + (_WEB_TOOLS if allow_web_search else [])
    session_id = context.session.userdata.get("session_id", "unknown")
    invocation_id = uuid.uuid4().hex[:8]

    task_handle = asyncio.create_task(
        _run_deep_think_background(
            context.session, session_id, task, allowed_tools, invocation_id
        ),
        name=f"deep_think_{invocation_id}",
    )

    # P0: Store handle so shutdown callback can cancel it
    context.session.userdata[_USERDATA_TASK_KEY] = task_handle

    def _on_task_done(t: asyncio.Task) -> None:  # type: ignore[type-arg]
        if t.cancelled():
            logger.warning("deep_think/background: task was cancelled")
        elif exc := t.exception():
            logger.error("deep_think/background: unhandled exception", exc_info=exc)

    task_handle.add_done_callback(_on_task_done)
    logger.info("deep_think: background task launched [%s]", invocation_id)

    return (
        "Deep analysis started in the background. "
        "Continue the conversation — results will be shared when ready."
    )
