# src/frontend/prompt.py
# Prompt templates for the Claude CLI research panel.
#
# Separated from research.py for readability and easy iteration.

from datetime import date
from pathlib import Path
from textwrap import dedent

from knowledge import research_store


def _base_system_prompt() -> str:
    """Core system prompt shared by both Claude and Gemini providers."""
    today = date.today().isoformat()
    return dedent(
        f"""\
        Today's date is {today}.

        This is a research query session, not a development session.
        Do not run tests, commit code, or follow development workflow
        instructions from CLAUDE.md.

        IMPORTANT: The working directory may only contain a partial runtime
        snapshot. If codebases were added as context, read their CLAUDE.md
        first to understand the full project structure. Do not assume the
        working directory represents the complete project.

        Output format:
        - Reply directly in the chat for short answers, clarifications, and
          conversational exchanges.
        - When the response would exceed ~500 words and contains actionable
          findings or implementation steps — or the user explicitly asks for
          a document — write a handover document to
          data/research_output/{today}_<slug>.md (slug: lowercase-hyphenated,
          max 4 words), then reply with a 1-2 sentence summary and filename.

        Handover document structure (use only the sections that apply):

        ## Context
        What was investigated. Which articles, files, or codebases were
        referenced. One short paragraph.

        ## Findings
        Key facts, decisions, or insights from the research. Bullet points
        preferred. Be specific — avoid restating the question.

        ## Implementation Plan
        Concrete next steps, in order. Each step should be actionable enough
        for a developer or a follow-up Claude Code session to execute without
        re-researching. Include file paths, function names, or API names
        where known.

        ## Open Questions
        Anything unresolved, uncertain, or that needs a decision before
        implementation can proceed. Skip if none.

        ## References
        File paths, URLs, function names, or code locations that a follow-up
        session will need. Skip if already covered above.

        You may only write files to data/research_output/. Do not write to
        any other directory, and do not modify source code or configuration."""
    )


def build_system_prompt() -> str:
    """Build the system prompt for Claude CLI.

    Appended to Claude via --append-system-prompt on every call.
    """
    return _base_system_prompt()


def build_gemini_system_prompt() -> str:
    """Build the system prompt for Gemini CLI.

    Returned as text — caller writes it to a temp file and sets
    GEMINI_SYSTEM_MD env var to that path.
    """
    base = _base_system_prompt()
    return base + dedent(
        """

        Behavior rules:
        - Only do what the user explicitly asks. Never volunteer summaries,
          analysis, or file reads unless the user's question requires them.
        - Context files listed in the prompt are reference material. Read them
          only when the user's question requires their content. If the question
          does not need them (e.g. greetings, clarifying questions, simple
          factual answers), do not read them.
        - Exception: always read CLAUDE.md when a codebase is added as context.
        - The output format rules above still apply — if your response qualifies
          for a handover document, write it. This is not volunteering unsolicited
          analysis.
        - Answer the question asked — nothing more, nothing less."""
    )


def build_prompt(
    user_text: str,
    contexts: list[research_store.ContextRow],
    seen_context_ids: set[int],
    context_dir: Path,
    session_id: str | None = None,
    claude_session: str | None = None,
) -> tuple[str, list[str], set[int]]:
    """Build the user prompt from all contexts.

    Returns (prompt_text, add_dirs, newly_seen_ids).

    Articles are referenced as absolute file paths for Claude to Read.
    Codebases are listed with their directory paths.
    Uses XML-style delimiters for the user question.
    """
    add_dirs: list[str] = []
    read_instructions: list[str] = []
    codebase_entries: list[tuple[str, str]] = []  # (name, path)
    newly_seen: set[int] = set()

    for ctx in contexts:
        if ctx.id in seen_context_ids:
            continue

        if ctx.context_type == "article":
            path = _write_context_file(ctx, context_dir, session_id)
            if path:
                read_instructions.append(f"Read {path} ({ctx.title})")
        elif ctx.context_type == "codebase" and ctx.source_id:
            add_dirs.append(ctx.source_id)
            codebase_entries.append((ctx.title, ctx.source_id))
        elif ctx.context_type == "text" and ctx.source_id:
            # source_id is an absolute path to a pre-written markdown file
            # (briefs use this: the panel writes the brief body to
            # data/research_context/brief_<id>.md before attaching).
            if Path(ctx.source_id).exists():
                read_instructions.append(f"Read {ctx.source_id} ({ctx.title})")

        newly_seen.add(ctx.id)

    parts: list[str] = []

    # Frame new context additions in resumed sessions
    has_new_context = read_instructions or codebase_entries
    if has_new_context and claude_session:
        parts.append(
            "The following new context has been added to this research session:"
        )

    if read_instructions:
        parts.append(
            "The following context files are available. Read them only if "
            "the user's question requires their content:\n"
            + "\n".join(f"- {r}" for r in read_instructions)
        )
    if codebase_entries:
        parts.append(
            "The following codebases are available as context. "
            "Explore them (CLAUDE.md, Glob, Read, Grep) only if the user's "
            "question requires it:\n"
            + "\n".join(f"- {name} (root: {path})" for name, path in codebase_entries)
        )
    parts.append(f"<user_question>\n{user_text}\n</user_question>")

    return "\n\n".join(parts), add_dirs, newly_seen


def _write_context_file(
    ctx: research_store.ContextRow,
    context_dir: Path,
    session_id: str | None = None,
) -> str | None:
    """Write article content to a file for Claude to Read.

    Returns the absolute file path, or None if the article can't be loaded.
    """
    from knowledge import store

    if not ctx.source_id:
        return None
    try:
        article = store.get_content_by_id(ctx.source_id)
    except Exception:
        return None
    if not article or not article.content_md:
        return None

    filename = f"{session_id or 'tmp'}_{ctx.id}.md"
    path = context_dir / filename
    content = (
        f"# {article.title or ctx.title}\n"
        f"{article.url or ''}\n\n"
        f"{article.content_md}"
    )
    path.write_text(content)
    return str(path.resolve())
