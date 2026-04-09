# tools/reasoning.py
# Claude Code CLI as a reasoning backend for complex analysis tasks.

import asyncio
import json
import logging
import shutil
import subprocess

from textwrap import dedent

from livekit.agents import RunContext, ToolError, function_tool

logger = logging.getLogger(__name__)

# Timeout for the Claude CLI subprocess (seconds).
_DEEP_THINK_TIMEOUT = 300

# Maximum characters of Claude's response to return to the LLM context.
_DEEP_THINK_MAX_RESPONSE = 6_000

# Base read-only tools always granted to the CLI.
_BASE_TOOLS = ["Read", "Glob", "Grep"]
_WEB_TOOLS = ["WebSearch", "WebFetch"]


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


def _run_claude_cli(prompt: str, allowed_tools: list[str]) -> str:
    """Invoke ``claude -p`` synchronously and return the result text.

    Meant to be called inside ``loop.run_in_executor``.
    Raises ToolError on non-zero exit and subprocess.TimeoutExpired on timeout.
    """
    result = subprocess.run(
        [
            "claude",
            "-p",
            prompt,
            "--output-format",
            "json",
            "--allowedTools",
            ",".join(allowed_tools),
            "--no-session-persistence",
        ],
        capture_output=True,
        text=True,
        timeout=_DEEP_THINK_TIMEOUT,
    )
    if result.returncode != 0:
        stderr_snippet = result.stderr[:300].strip()
        logger.error("CLI returned %d: %s", result.returncode, stderr_snippet)
        raise ToolError(
            "Deep analysis failed. Claude may be unavailable or "
            "authentication has expired."
        )
    try:
        parsed = json.loads(result.stdout)
        return str(parsed.get("result", ""))
    except (json.JSONDecodeError, KeyError):
        return result.stdout.strip()


# --------------- function tool ---------------


@function_tool()
async def deep_think(
    context: RunContext,
    task: str,
    allow_web_search: bool = False,
) -> str:
    """Delegate a reasoning or research task to a more powerful AI backend.

    Call ONLY on explicit user request for deeper analysis — e.g.
    "think harder", "dig deeper", "analyze this more carefully",
    "compare these two articles", "what's the broader significance".
    Do NOT call for simple Q&A, newsletter listing, or searching past
    sessions (use recall for that).

    Unlike recall (which retrieves stored knowledge), this tool performs
    NEW synthesis or multi-step reasoning on the task you describe.

    Takes 10–60 seconds. Tell the user it will take a moment before calling.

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
    prompt = _build_prompt(task)

    loop = asyncio.get_running_loop()
    try:
        analysis = await loop.run_in_executor(
            None, lambda: _run_claude_cli(prompt, allowed_tools)
        )
    except subprocess.TimeoutExpired:
        logger.error("deep_think: timed out after %ds", _DEEP_THINK_TIMEOUT)
        raise ToolError(
            "Deep analysis timed out. The question may be too broad — "
            "try being more specific."
        )

    if not analysis:
        logger.warning("deep_think: empty response")
        return "The analysis didn't produce a result. Try rephrasing the question."

    if len(analysis) > _DEEP_THINK_MAX_RESPONSE:
        analysis = analysis[:_DEEP_THINK_MAX_RESPONSE] + "…"
        logger.info("deep_think: truncated to %d chars", _DEEP_THINK_MAX_RESPONSE)

    logger.info("deep_think: completed, %d chars", len(analysis))
    return analysis
