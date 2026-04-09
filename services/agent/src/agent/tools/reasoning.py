# tools/reasoning.py
# Claude Code CLI as a reasoning backend for complex analysis tasks.
#
# Runs `claude -p` with stream-json output in a background asyncio task
# so the voice agent can continue interacting with the user. Results are
# injected back into the conversation via generate_reply() when ready.

import asyncio
import json
import logging
import shutil
import subprocess

from textwrap import dedent

from livekit.agents import AgentSession, RunContext, ToolError, function_tool

logger = logging.getLogger(__name__)

# Timeout for the Claude CLI subprocess (seconds).
_DEEP_THINK_TIMEOUT = 300

# Maximum characters of Claude's response to return to the LLM context.
_DEEP_THINK_MAX_RESPONSE = 6_000

# Base read-only tools always granted to the CLI.
_BASE_TOOLS = ["Read", "Glob", "Grep"]
_WEB_TOOLS = ["WebSearch", "WebFetch"]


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


def _build_prompt(task: str) -> str:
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


# --------------- streaming subprocess ---------------


def _log_stream_event(event: dict) -> None:
    """Log a single stream-json event with structured fields."""
    event_type = event.get("type", "unknown")

    if event_type == "system":
        subtype = event.get("subtype", "")
        if subtype == "init":
            model = event.get("model", "unknown")
            logger.info("deep_think/stream: init — model=%s", model)
        else:
            logger.debug("deep_think/stream: system/%s", subtype)

    elif event_type == "assistant":
        msg = event.get("message", {})
        content_blocks = msg.get("content", [])
        for block in content_blocks:
            block_type = block.get("type", "")
            if block_type == "tool_use":
                tool_name = block.get("name", "unknown")
                logger.info("deep_think/stream: tool_use — %s", tool_name)
            elif block_type == "text":
                text_len = len(block.get("text", ""))
                logger.debug("deep_think/stream: text chunk — %d chars", text_len)

    elif event_type == "result":
        duration_ms = event.get("duration_ms", 0)
        cost_usd = event.get("total_cost_usd", 0)
        usage = event.get("usage", {})
        logger.info(
            "deep_think/stream: result — duration=%dms cost=$%.4f "
            "input_tokens=%d output_tokens=%d",
            duration_ms,
            cost_usd,
            usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0),
            usage.get("output_tokens", 0),
        )

    elif event_type == "rate_limit_event":
        info = event.get("rate_limit_info", {})
        logger.debug(
            "deep_think/stream: rate_limit — status=%s", info.get("status", "unknown")
        )

    else:
        logger.debug("deep_think/stream: %s", event_type)


async def _run_claude_streaming(prompt: str, allowed_tools: list[str]) -> str:
    """Run ``claude -p`` with stream-json output, log events, return result text."""
    proc = await asyncio.create_subprocess_exec(
        "claude",
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        "--allowedTools",
        ",".join(allowed_tools),
        "--no-session-persistence",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    result_text = ""
    assert proc.stdout is not None  # for type checker

    try:
        async with asyncio.timeout(_DEEP_THINK_TIMEOUT):
            async for raw_line in proc.stdout:
                line = raw_line.decode().strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("deep_think/stream: non-JSON line: %s", line[:100])
                    continue

                _log_stream_event(event)

                # Extract result text from the final result event
                if event.get("type") == "result":
                    result_text = event.get("result", "")

    except TimeoutError:
        logger.error("deep_think: subprocess timed out after %ds", _DEEP_THINK_TIMEOUT)
        proc.kill()
        await proc.wait()
        raise

    await proc.wait()

    if proc.returncode != 0:
        stderr_bytes = await proc.stderr.read() if proc.stderr else b""
        stderr_snippet = stderr_bytes.decode()[:300].strip()
        logger.error("deep_think: CLI returned %d: %s", proc.returncode, stderr_snippet)
        raise ToolError(
            "Deep analysis failed. Claude may be unavailable or "
            "authentication has expired."
        )

    return result_text


# --------------- background task ---------------


async def _run_deep_think_background(
    session: AgentSession,
    task: str,
    allowed_tools: list[str],
) -> None:
    """Background task: run Claude CLI and inject result into conversation."""
    prompt = _build_prompt(task)

    try:
        analysis = await _run_claude_streaming(prompt, allowed_tools)
    except (TimeoutError, ToolError) as exc:
        logger.error("deep_think/background: failed — %s", exc)
        session.generate_reply(
            instructions=(
                "The deep analysis you started earlier could not be completed. "
                "Briefly apologise and suggest the user try a more specific question."
            )
        )
        return
    except Exception:
        logger.exception("deep_think/background: unexpected error")
        session.generate_reply(
            instructions=(
                "The deep analysis encountered an unexpected error. "
                "Briefly apologise to the user."
            )
        )
        return

    if not analysis:
        logger.warning("deep_think/background: empty result")
        session.generate_reply(
            instructions=(
                "The deep analysis finished but produced no result. "
                "Let the user know and suggest rephrasing the question."
            )
        )
        return

    if len(analysis) > _DEEP_THINK_MAX_RESPONSE:
        analysis = analysis[:_DEEP_THINK_MAX_RESPONSE] + "…"
        logger.info(
            "deep_think/background: truncated to %d chars", _DEEP_THINK_MAX_RESPONSE
        )

    logger.info("deep_think/background: completed, %d chars", len(analysis))

    session.generate_reply(
        instructions=(
            "The deep analysis you started earlier is now complete. "
            "Share these findings with the user in a conversational way:\n\n"
            f"{analysis}"
        )
    )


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

    _check_cli_available()
    _check_cli_auth()

    allowed_tools = _BASE_TOOLS + (_WEB_TOOLS if allow_web_search else [])

    asyncio.create_task(
        _run_deep_think_background(context.session, task, allowed_tools)
    )

    return (
        "Deep analysis started in the background. "
        "Continue the conversation — results will be shared when ready."
    )
