# tools/reasoning.py
# Claude Code CLI as a reasoning backend for complex analysis tasks.
#
# Runs `claude -p` with JSON output in a background asyncio task so the
# voice agent can continue interacting with the user. Progress and results
# are written to sessions.db via append_tool_call for inspectability.
# Results are injected back via session.generate_reply() as a two-pass
# delivery: headline summary first, full details on request.

import asyncio
import json
import logging
import re
import shutil
import subprocess
import uuid

from textwrap import dedent

from core.notes import save_note as _save_note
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
        logger.debug("auth OK")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
        logger.warning("auth check failed — %s", exc)


# --------------- prompt building ---------------


def _build_subagent_prompt(task: str) -> str:
    """Build the system + task prompt sent to the Claude CLI."""
    return dedent(
        f"""\
        You are a research and reasoning assistant. Your output will be saved
        as a markdown note and also summarised aloud by a voice assistant.

        Formatting rules:
        - Use valid markdown: headings (##), bullet points, bold for emphasis.
        - Write in full sentences. Be structured and scannable.
        - Do not include your reasoning steps. Give the conclusion directly.
        - Keep the total response under 300 words.

        <task>{task}</task>"""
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


async def _run_claude(
    session: AgentSession, prompt: str, allowed_tools: list[str]
) -> dict:
    """Run ``claude -p`` with JSON output and return the parsed response.

    Returns the full JSON dict (contains ``result``, ``session_id``,
    ``duration_ms``, ``total_cost_usd``, ``usage``, etc.).

    Stores the process handle on session.userdata so cancel_deep_think
    can kill it.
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
        "--mcp-config",
        '{"mcpServers":{}}',
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    # Store proc handle so cancel_deep_think can kill the subprocess
    session.userdata[_USERDATA_PROC_KEY] = proc

    logger.info("deep_think/proc: started — pid=%d", proc.pid)

    async def _heartbeat() -> None:
        elapsed = 0
        while True:
            await asyncio.sleep(15)
            elapsed += 15
            if proc.returncode is not None:
                return
            logger.info(
                "deep_think/proc: alive — pid=%d elapsed=%ds", proc.pid, elapsed
            )

    heartbeat_task = asyncio.create_task(_heartbeat())

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=_DEEP_THINK_TIMEOUT
        )
    except asyncio.CancelledError:
        logger.warning("deep_think/proc: cancelled — killing pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise
    except asyncio.TimeoutError:
        logger.error("deep_think/proc: timed out — pid=%d", proc.pid)
        proc.kill()
        await proc.wait()
        raise
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass
        session.userdata.pop(_USERDATA_PROC_KEY, None)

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
        logger.warning("deep_think/proc: non-JSON stdout, using raw text")
        response = {"result": stdout_bytes.decode().strip()}

    duration = response.get("duration_ms", 0)
    cost = response.get("total_cost_usd", 0)
    usage = response.get("usage", {})
    result_text = str(response.get("result", ""))
    word_count = len(result_text.split())
    input_tokens = (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0)
    )
    logger.info(
        "deep_think/proc: finished — pid=%d duration=%dms cost=$%.4f "
        "input=%d output=%d result=%d chars/%d words",
        proc.pid,
        duration,
        cost,
        input_tokens,
        usage.get("output_tokens", 0),
        len(result_text),
        word_count,
    )

    return response


# --------------- result injection ---------------


def _save_research_note(task: str, analysis: str) -> None:
    """Save the full analysis to notes for future recall."""
    try:
        path = _save_note(
            analysis,
            f"Deep Research Result: {task[:80]}",
            "",
            "deep_think",
        )
        logger.info("deep_think/notes: saved to %s", path)
    except OSError as exc:
        logger.error("deep_think/notes: failed to save — %s", exc)


def _inject_result(session: AgentSession, task: str, analysis: str) -> None:
    """Save full analysis to notes, then deliver summary via instructions.

    FIXME: generate_reply(instructions=...) from a background task is
    unreliable — it works when the agent is idle but gets silently dropped
    when the agent is mid-turn (speaking or executing another tool).
    Possible fixes:
    1. Store result on userdata, let the LLM pick it up on next idle turn
    2. Use a LiveKit speech completion callback to queue injection after
       current speech finishes
    3. Accept idle-only delivery — result is in notes and session store,
       user can ask "what about that research?" to surface it
    """
    # Save full result to notes (persistent, searchable via recall)
    _save_research_note(task, analysis)

    try:
        session.interrupt()
    except RuntimeError:
        pass  # Nothing playing or session closing — fine

    # Use instructions only (not user_input) so the raw analysis doesn't
    # enter chat history as a fake "user" message. The LLM's summary
    # response WILL be in history for follow-ups. Full text is in notes.
    try:
        session.generate_reply(
            instructions=(
                "The deep analysis just completed. Here is the full result:\n\n"
                f"{analysis}\n\n"
                "Respond in two parts:\n"
                "Part 1 — Spoken now (strictly 2 sentences max): "
                "Announce the result is ready, then give a single headline "
                "finding. No markdown. No lists. Spoken prose only.\n"
                "Part 2 — Offer (1 sentence): "
                "Ask the user whether they want more details or have "
                "specific questions. Mention the full analysis has been "
                "saved to notes for later reference.\n"
                "Do NOT read out the full analysis."
            ),
        )
        logger.info("deep_think/inject: generate_reply called (two-pass)")
    except RuntimeError as exc:
        logger.error("deep_think/inject: generate_reply failed — %s", exc)
        try:
            session.say(
                f"I finished the deep analysis. Here's what I found. {analysis}"
            )
        except RuntimeError as say_exc:
            logger.error("deep_think/inject: say() also failed — %s", say_exc)


def _inject_error(session: AgentSession, error_msg: str) -> None:
    """Inject an error notification into the conversation via generate_reply."""
    try:
        session.generate_reply(
            user_input=f"[Deep analysis failed: {error_msg}]",
            instructions=(
                "The deep analysis encountered an error. Acknowledge briefly, "
                "explain it's unavailable right now, and offer to help with "
                "what you already know instead. "
                "Keep it under 40 words. No markdown."
            ),
        )
    except RuntimeError:
        try:
            session.say(f"Sorry, the deep analysis failed. {error_msg}")
        except RuntimeError:
            logger.error("deep_think/inject: could not notify user of error")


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
        response = await _run_claude(session, prompt, allowed_tools)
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
        error_msg = str(exc) or type(exc).__name__
        append_tool_call(
            session_id,
            "deep_think",
            arguments=args_with_id,
            result=f"status:failed — {error_msg}",
            is_error=True,
        )
        _inject_error(session, error_msg)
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
        _inject_error(session, str(exc))
        return
    finally:
        # Clear task handle so new invocations are allowed
        session.userdata.pop(_USERDATA_TASK_KEY, None)

    analysis = str(response.get("result", ""))

    if not analysis:
        append_tool_call(
            session_id, "deep_think", arguments=args_with_id, result="status:empty"
        )
        _inject_error(session, "The analysis produced no result")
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
    _inject_result(session, task, analysis)


# --------------- cancel tool ---------------


def _cancel_deep_think_impl(session: AgentSession) -> bool:
    """Cancel a running deep_think background task.

    Kills the subprocess if running, then cancels the asyncio task.
    Returns True if a task was cancelled, False if nothing was running.
    """
    cancelled = False

    # Kill the subprocess first so it doesn't linger
    proc = session.userdata.get(_USERDATA_PROC_KEY)
    if proc and proc.returncode is None:
        logger.info("deep_think: killing subprocess pid=%d", proc.pid)
        proc.kill()
        cancelled = True

    # Then cancel the asyncio task
    task: asyncio.Task | None = session.userdata.get(_USERDATA_TASK_KEY)
    if task and not task.done():
        logger.info("deep_think: cancelling background task")
        task.cancel()
        cancelled = True

    return cancelled


def cancel_deep_think(session: AgentSession) -> None:
    """Cancel a running deep_think background task.

    Safe to call from shutdown callbacks.
    """
    _cancel_deep_think_impl(session)


@function_tool()
async def cancel_deep_analysis(context: RunContext) -> str:
    """Cancel a deep analysis that is currently running in the background.

    Call this when the user explicitly asks to stop or cancel — e.g.
    "never mind", "cancel it", "stop the analysis", "forget it".
    Do NOT call this proactively or when the user merely changes the subject.
    """
    cancelled = _cancel_deep_think_impl(context.session)
    if cancelled:
        logger.info("cancel_deep_analysis: cancelled by user request")
        return "Deep analysis cancelled."
    return "No deep analysis is currently running."


# --------------- main tool ---------------


@function_tool()
async def deep_think(
    context: RunContext,
    task: str,
    allow_web_search: bool = False,
) -> str:
    """Delegate a complex reasoning or research task to a more powerful AI
    backend. The analysis runs in the background (30-120 seconds). You can
    keep talking to the user while it works — results are injected back
    when ready.

    USE this tool when the user explicitly signals they want more depth —
    e.g. "think harder about this", "dig deeper", "analyze this more
    carefully", "compare these two articles", "what's the broader
    significance", "give me a thorough breakdown".

    DO NOT USE for:
    - Direct questions you can answer from context ("what did the article say?")
    - Newsletter listing or article retrieval (use list_newsletters / fetch)
    - Searching conversation history (use recall)
    - Clarifying or restating your own previous response
    - Any task completable in one or two sentences

    Unlike recall (retrieves stored knowledge), this tool performs NEW
    multi-step synthesis. Prefer it only when genuine depth is needed.

    Args:
        task: What to analyze. Include the article title, key claims, and
            the exact question. More context produces better results.
        allow_web_search: Set True ONLY when the user explicitly asks to
            look something up online ("search for", "look it up", "check
            online"). Do NOT infer this from general curiosity questions.
    """
    logger.info("deep_think: task=%r web=%s", task, allow_web_search)

    # Guard against concurrent calls
    existing: asyncio.Task | None = context.session.userdata.get(_USERDATA_TASK_KEY)
    if existing and not existing.done():
        return "A deep analysis is already in progress. Please wait for it to finish."

    # Pre-flight checks. Both raise ToolError on failure, which LiveKit
    # returns to the LLM as a tool error message.
    _check_cli_available()
    _check_cli_auth()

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

    # Store handle so shutdown callback and cancel tool can reach it
    context.session.userdata[_USERDATA_TASK_KEY] = task_handle

    def _on_task_done(t: asyncio.Task) -> None:  # type: ignore[type-arg]
        if t.cancelled():
            logger.warning("deep_think/background: task was cancelled")
        elif exc := t.exception():
            logger.error("deep_think/background: unhandled exception", exc_info=exc)

    task_handle.add_done_callback(_on_task_done)
    logger.info("deep_think: background task launched [%s]", invocation_id)

    return (
        f"Deep analysis started in the background (task id: {invocation_id}). "
        "Continue the conversation — results will be shared when ready. "
        "If the user asks whether it is still running, tell them yes and that "
        "it typically takes 30 to 120 seconds."
    )
