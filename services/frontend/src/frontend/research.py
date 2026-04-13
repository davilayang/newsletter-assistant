# src/frontend/research.py
# Research panel — text chat with Claude Code CLI about articles.
#
# Context comes from raw_store.db (most recent fetched article).
# Claude has Read/Glob/Grep access to the codebase and Write access
# to data/research_output/ for saving analysis documents.
# Session state persists in research.db (survives cookie clear / browser switch).

import logging

from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from core.claude_cli import run_claude, sanitise_input
from core.notes import save_note
from knowledge import research_store, store
from nicegui import app, run, ui

from .theme import theme

log = logging.getLogger(__name__)

# Maximum article content chars to include in the prompt context.
# Set high (50K ≈ 12K tokens) since Claude CLI uses subscription auth
# (no per-token cost) and articles lose meaning when heavily truncated.
_MAX_ARTICLE_CONTEXT = 50_000

# Directory where Claude writes research output documents.
_OUTPUT_DIR = Path("data/research_output")

# Browser storage key — only stores pointer to active DB session.
_STORAGE_KEY = "research_panel"

# Tools granted to Claude for research — read codebase + write new files.
# Note: path-scoped Write(dir/**) doesn't work in -p mode (known CLI bug).
# Using acceptEdits permission mode instead — allows Write but not Edit.
_RESEARCH_TOOLS = ["Read", "Glob", "Grep", "Write"]
_RESEARCH_DENIED = ["Bash", "Edit"]
_PERMISSION_MODE = "acceptEdits"

# System prompt appended to instruct Claude on output format
_SYSTEM_PROMPT = (
    "When the user asks for analysis, planning, or implementation details, "
    "write your response as a markdown file to data/research_output/ with a "
    "descriptive filename (e.g. data/research_output/2026-04-11_llm-wiki-improvements.md). "
    "Then give a brief 2-3 sentence summary of what you wrote. "
    "For short answers or follow-up questions, respond directly without writing a file."
)


class ResearchPanel:
    """Manages the research tab UI and Claude CLI interaction."""

    def __init__(self) -> None:
        self._processing = False
        self._selected_article: store.ContentRow | None = None
        self._session_id: str | None = None
        # UI elements — assigned in build(), never None after construction
        self._input: ui.textarea
        self._send_btn: ui.button
        self._context_card: ui.card
        self._context_title: ui.label
        self._context_url: ui.label
        self._empty_state: ui.column
        self._empty_state_label: ui.label
        self._message_container: ui.column
        self._doc_container: ui.column

    def _get_session_id(self) -> str | None:
        """Get the active research session ID from browser storage."""
        state = app.storage.user.get(_STORAGE_KEY, {})
        return state.get("research_session_id")

    def _set_session_id(self, research_session_id: str | None) -> None:
        """Store the active research session ID in browser storage."""
        app.storage.user[_STORAGE_KEY] = {
            "research_session_id": research_session_id,
        }
        self._session_id = research_session_id

    def build(self) -> "ResearchPanel":
        """Build the research panel UI."""
        _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        with ui.column().classes("w-full q-px-md q-pb-md q-pt-sm"):
            # New session button
            with ui.row().classes("w-full justify-end q-pb-xs"):
                ui.label("Research").classes("text-subtitle1 text-weight-medium")
                ui.space()
                ui.button("+ New", on_click=self._new_session).props(
                    f"outline no-caps rounded color={theme.component('btn_fetch')}"
                )

            # Article context card — compact
            self._context_card = ui.card().classes(
                "w-full q-pa-sm content-card research-context-card"
            )
            self._context_card.set_visibility(False)
            with self._context_card:
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    ui.icon("article", size="sm").style(
                        "color: var(--clr-accent)"
                    ).props('aria-hidden="true"')
                    self._context_title = (
                        ui.label("No article loaded")
                        .classes("text-body2 text-weight-medium")
                        .style(
                            "overflow: hidden; text-overflow: ellipsis;"
                            " white-space: nowrap; flex: 1; min-width: 0"
                        )
                    )
                    self._context_url = (
                        ui.label("")
                        .classes("text-caption text-grey")
                        .style(
                            "overflow: hidden; text-overflow: ellipsis;"
                            " white-space: nowrap; max-width: 120px"
                        )
                    )
                    ui.button(icon="close", on_click=self._clear_context).props(
                        'flat round dense size=xs aria-label="Clear article context"'
                    ).style("color: var(--clr-destructive)")

            # Chat section — same content-card pattern as voice transcript
            with ui.card().classes("w-full content-card"):
                # Empty state
                self._empty_state = ui.column().classes(
                    "w-full items-center q-py-lg gap-2"
                )
                with self._empty_state:
                    ui.icon("science", size="3rem").style("color: var(--clr-accent)")
                    self._empty_state_label = ui.label(
                        "No articles fetched yet."
                    ).classes("text-body2 text-grey text-center")

                # Message area (chat bubbles) — scrollable
                self._message_container = (
                    ui.column()
                    .classes("w-full gap-3 q-pa-sm")
                    .style("overflow-y: auto; max-height: 60vh")
                )

                # Input area
                with ui.row().classes("w-full items-end gap-2 q-pt-sm"):
                    self._input = (
                        ui.textarea(placeholder="Ask about this article...")
                        .classes("flex-1")
                        .props("outlined dense autogrow rows=1 max-rows=6 disable")
                    )
                    self._send_btn = ui.button(icon="send").props(
                        "flat round dense disable"
                    )

            # Document viewer — separate card below chat
            self._doc_container = ui.column().classes(
                "w-full q-pa-none research-doc-expansion"
            )

            # Wire events
            self._input.on(
                "keydown.enter",
                self._on_send,
                js_handler="(e) => { if (e.shiftKey) return; e.preventDefault(); emit(); }",
            )
            self._send_btn.on("click", self._on_send)

        # Load session from DB, restore UI via one-shot async timer
        self._session_id = self._get_session_id()
        ui.timer(0, self._init_async, once=True)

        # Poll for new articles every 60 seconds (aligned with page content refresh)
        ui.timer(60.0, self._load_latest_article)

        return self

    async def _init_async(self) -> None:
        """Async initialisation — loads article, messages, and docs from DB."""
        await self._load_latest_article()
        await self._restore_messages()
        await self._render_last_doc()

    async def _load_latest_article(self) -> None:
        """Load the most recent article from raw_store.db."""
        try:
            contents = await run.io_bound(store.get_contents, since=date.today())
            articles = [
                c for c in contents if c.scrape_status != "pending" and c.content_md
            ]
        except Exception:
            log.debug("research: failed to query store", exc_info=True)
            articles = []

        if not articles:
            try:
                recent = await run.io_bound(store.get_contents, scrape_status="full")
                articles = [c for c in recent if c.content_md][-5:]
            except Exception:
                articles = []

        if articles:
            latest = articles[-1]
            # Freeze context once a session has started — silently
            # swapping the article mid-conversation would confuse the user.
            if self._session_id:
                messages = await run.io_bound(
                    research_store.get_messages, self._session_id
                )
                if messages:
                    return
            self._selected_article = latest
            self._update_context_ui()

    async def _restore_messages(self) -> None:
        """Restore chat messages from research.db after page reload."""
        if not self._session_id:
            return
        messages = await run.io_bound(research_store.get_messages, self._session_id)
        if not messages:
            return
        self._message_container.clear()
        with self._message_container:
            for msg in messages:
                if msg.role == "user":
                    ui.chat_message(text=msg.content, name="You", sent=True).classes(
                        "chat-msg-user"
                    )
                elif msg.role == "error":
                    ui.chat_message(text=msg.content, name="Claude").classes(
                        "chat-msg-error"
                    )
                else:
                    ui.chat_message(text=msg.content, name="Claude").classes(
                        "chat-msg-assistant"
                    )

    async def _render_last_doc(self) -> None:
        """Render the last document written by Claude."""
        if not self._session_id:
            return
        doc = await run.io_bound(research_store.get_latest_document, self._session_id)
        if not doc:
            return
        path = Path(doc.file_path)
        # Validate path stays within output dir to prevent traversal
        try:
            path.resolve().relative_to(_OUTPUT_DIR.resolve())
        except ValueError:
            log.warning("research: doc path outside output dir — %s", path)
            return
        title = doc.title or path.name
        if path.exists():
            content = await run.io_bound(path.read_text)
            self._render_doc_content(title, content)
        else:
            # File deleted but content in DB — render from DB
            self._render_doc_content(title, doc.content)

    def _render_doc(self, path: Path, title: str | None = None) -> None:
        """Render a markdown document in a collapsible expansion panel."""
        content = path.read_text()
        # Use human-readable title from H1 if available
        if not title:
            for line in content.splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break
        self._render_doc_content(title or path.name, content)

    def _render_doc_content(self, title: str, content: str) -> None:
        """Render markdown content in a collapsible expansion panel."""
        self._doc_container.clear()
        with self._doc_container:
            with ui.expansion(title, icon="description", value=False).classes(
                "w-full"
            ).props("dense header-class=text-caption"):
                with ui.card().classes("w-full q-pa-md").props("flat bordered"):
                    ui.markdown(content, extras=["fenced-code-blocks"]).classes(
                        "w-full"
                    )

    async def _find_new_doc(self) -> Path | None:
        """Check if Claude wrote a new document to the output directory.

        Only considers files modified after the current session was created,
        preventing cross-session file pickup in multi-user scenarios.
        """
        if not _OUTPUT_DIR.exists() or not self._session_id:
            return None

        # Only consider files created during this session
        session = await run.io_bound(research_store.get_session, self._session_id)
        if not session:
            return None
        session_start = session.created_at.timestamp()

        files = sorted(
            (f for f in _OUTPUT_DIR.glob("*.md") if f.stat().st_mtime >= session_start),
            key=lambda f: f.stat().st_mtime,
        )
        if not files:
            return None
        latest = files[-1]
        # Check against DB — skip if already tracked
        existing = await run.io_bound(
            research_store.get_latest_document, self._session_id
        )
        if existing and existing.file_path == str(latest):
            return None
        return latest

    def _update_context_ui(self) -> None:
        """Update the context card based on selected article."""
        article = self._selected_article
        if article:
            title = article.title or article.url or article.content_id
            self._context_title.set_text(title)
            hostname = urlparse(article.url or "").hostname or ""
            self._context_url.set_text(hostname)
            self._context_card.set_visibility(True)
            self._empty_state.set_visibility(False)
            self._message_container.set_visibility(True)
            self._input.props(remove="disable")
            self._send_btn.props(remove="disable")
        else:
            self._context_card.set_visibility(False)
            self._empty_state.set_visibility(True)
            self._message_container.set_visibility(False)
            self._input.props(add="disable")
            self._send_btn.props(add="disable")

    async def _clear_context(self) -> None:
        """Clear the article context and reset the panel."""
        self._selected_article = None
        self._set_session_id(None)
        self._message_container.clear()
        self._doc_container.clear()
        self._empty_state_label.set_text("Context cleared. Select an article to start.")
        self._update_context_ui()

    async def _new_session(self) -> None:
        """Start a fresh research session, keeping the current article context."""
        self._set_session_id(None)
        self._message_container.clear()
        self._doc_container.clear()
        # Re-load latest article so the new session picks it up
        await self._load_latest_article()

    async def _ensure_session(self) -> str:
        """Get or create a research session. Adds article context on creation."""
        if self._session_id:
            # Verify session still exists
            session = await run.io_bound(research_store.get_session, self._session_id)
            if session:
                return self._session_id

        # Create new session
        sid = await run.io_bound(research_store.create_session)
        self._set_session_id(sid)

        # Add article as context
        article = self._selected_article
        if article:
            await run.io_bound(
                research_store.add_context,
                sid,
                context_type="article",
                title=article.title or article.url or article.content_id,
                source_id=article.content_id,
                url=article.url,
                content_preview=(article.content_md or "")[:200],
            )

        return sid

    async def _on_send(self) -> None:
        """Handle user submitting a question."""
        if self._processing:
            return
        # Need either an article or a resumed Claude session to send
        has_claude_session = False
        if self._session_id:
            session = await run.io_bound(research_store.get_session, self._session_id)
            has_claude_session = bool(session and session.claude_session)
        if not self._selected_article and not has_claude_session:
            return
        text = self._input.value.strip()
        if not text:
            return

        text = sanitise_input(text)
        self._input.set_value("")

        # Ensure we have a DB session
        sid = await self._ensure_session()

        # Persist user message
        await run.io_bound(research_store.add_message, sid, "user", text)
        with self._message_container:
            ui.chat_message(text=text, name="You", sent=True).classes("chat-msg-user")

        # Show loading
        self._processing = True
        self._input.props(add="disable")
        self._send_btn.props(add="disable loading")

        with self._message_container:
            spinner_msg = ui.chat_message(name="Claude").classes("chat-msg-assistant")
            with spinner_msg:
                with ui.row().classes("items-center gap-2").props(
                    'role="status" aria-live="polite"'
                ):
                    ui.spinner(size="sm")
                    ui.label("Researching...")

        self._scroll_to_bottom()
        spinner_deleted = False

        try:
            article = self._selected_article

            # Get Claude CLI session ID for --resume
            session = await run.io_bound(research_store.get_session, sid)
            claude_session = session.claude_session if session else None

            if claude_session:
                prompt = text
            else:
                if not article:
                    raise RuntimeError("No article context for first turn")
                article_content = (article.content_md or "")[:_MAX_ARTICLE_CONTEXT]
                prompt = self._build_article_prompt(text, article, article_content)

            try:
                response = await run_claude(
                    prompt,
                    resume_session=claude_session,
                    persist_session=True,
                    allowed_tools=_RESEARCH_TOOLS,
                    denied_tools=_RESEARCH_DENIED,
                    system_prompt=_SYSTEM_PROMPT,
                    permission_mode=_PERMISSION_MODE,
                )
            except RuntimeError as exc:
                if "No conversation found" in str(exc) and claude_session:
                    log.warning(
                        "research: stale claude session %s, starting fresh",
                        claude_session,
                    )
                    await run.io_bound(
                        research_store.update_session, sid, claude_session=None
                    )
                    if not article:
                        raise RuntimeError(
                            "No article context for fresh start"
                        ) from exc
                    article_content = (article.content_md or "")[:_MAX_ARTICLE_CONTEXT]
                    response = await run_claude(
                        self._build_article_prompt(text, article, article_content),
                        persist_session=True,
                        allowed_tools=_RESEARCH_TOOLS,
                        denied_tools=_RESEARCH_DENIED,
                        system_prompt=_SYSTEM_PROMPT,
                        permission_mode=_PERMISSION_MODE,
                    )
                else:
                    raise

            result = response.get("result", "")
            new_claude_session = response.get("session_id")
            if new_claude_session:
                await run.io_bound(
                    research_store.update_session,
                    sid,
                    claude_session=new_claude_session,
                )

            # Remove spinner, add response in chat
            spinner_msg.delete()
            spinner_deleted = True

            # Check if Claude wrote a document
            document_id = None
            new_doc = await self._find_new_doc()
            if new_doc:
                try:
                    content = new_doc.read_text()
                except FileNotFoundError:
                    log.warning("research: doc disappeared — %s", new_doc)
                else:
                    title = None
                    for line in content.splitlines():
                        if line.startswith("# "):
                            title = line[2:].strip()
                            break
                    document_id = await run.io_bound(
                        research_store.add_document,
                        sid,
                        str(new_doc),
                        content,
                        title=title,
                    )
                    self._render_doc(new_doc)
                    log.info("research: document written — %s", new_doc)

            # Persist Claude message
            await run.io_bound(
                research_store.add_message,
                sid,
                "claude",
                result,
                document_id=document_id,
            )
            with self._message_container:
                ui.chat_message(text=result, name="Claude").classes(
                    "chat-msg-assistant"
                )

            # Save to notes silently
            await run.io_bound(self._save_to_notes, text, result)

        except Exception as exc:
            if not spinner_deleted:
                spinner_msg.delete()
                spinner_deleted = True
            log.error("research: Claude CLI failed — %s", exc)
            error_type = type(exc).__name__
            error_text = f"Error: {error_type} — {exc}"
            await run.io_bound(research_store.add_message, sid, "error", error_text)
            with self._message_container:
                ui.chat_message(
                    text=error_text,
                    name="Claude",
                ).classes("chat-msg-error")

        finally:
            self._processing = False
            self._send_btn.props(remove="loading")
            if self._selected_article or has_claude_session:
                self._input.props(remove="disable")
                self._send_btn.props(remove="disable")
                self._input.run_method("focus")
            self._scroll_to_bottom()

    @staticmethod
    def _build_article_prompt(
        question: str, article: store.ContentRow, article_content: str
    ) -> str:
        """Build a first-turn prompt with article context."""
        return (
            f"Article context:\n"
            f"Title: {article.title}\n"
            f"URL: {article.url}\n\n"
            f"{article_content}\n\n"
            f"---\n"
            f"Question: {question}"
        )

    def _save_to_notes(self, question: str, result: str) -> None:
        """Save the research result to notes."""
        title = self._selected_article.title if self._selected_article else "Research"
        try:
            save_note(
                result,
                f"Research: {title} — {question[:60]}",
                "",
                "research",
            )
        except OSError as exc:
            log.error("research: failed to save note — %s", exc)

    async def load_session(self, research_session_id: str) -> None:
        """Load a past research session by ID. Called from the sidebar."""
        session = await run.io_bound(research_store.get_session, research_session_id)
        if not session:
            log.warning("research: session %s not found", research_session_id)
            return

        self._set_session_id(research_session_id)

        # Restore article context from DB and look up the ContentRow
        ctxs = await run.io_bound(research_store.get_contexts, research_session_id)
        article_ctx = next((c for c in ctxs if c.context_type == "article"), None)
        if article_ctx:
            self._context_title.set_text(article_ctx.title)
            hostname = urlparse(article_ctx.url or "").hostname or ""
            self._context_url.set_text(hostname)
            self._context_card.set_visibility(True)
            self._empty_state.set_visibility(False)
            # Look up the original article so _on_send works
            if article_ctx.source_id:
                try:
                    content = await run.io_bound(
                        store.get_content_by_id, article_ctx.source_id
                    )
                    if content:
                        self._selected_article = content
                except Exception:
                    log.debug(
                        "research: could not look up article %s", article_ctx.source_id
                    )

        # Enable input if we have a resumed Claude session (article context
        # is already in the CLI session history) or a selected article
        if session.claude_session or self._selected_article:
            self._message_container.set_visibility(True)
            self._input.props(remove="disable")
            self._send_btn.props(remove="disable")

        # Restore messages and last doc
        await self._restore_messages()
        await self._render_last_doc()

    def _scroll_to_bottom(self) -> None:
        """Scroll the message container to the bottom."""
        ui.run_javascript(
            f"const el = getElement({self._message_container.id}).$el;"
            "el.scrollTop = el.scrollHeight;"
        )


def build_research_panel() -> ResearchPanel:
    """Build and return the research panel. Called from page.py."""
    return ResearchPanel().build()
