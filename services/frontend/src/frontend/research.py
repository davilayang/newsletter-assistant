# src/frontend/research.py
# Research panel — text chat with Claude Code CLI about articles.
#
# Context comes from raw_store.db (most recent fetched article).
# Claude has Read/Glob/Grep access to the codebase and Write access
# to data/research_output/ for saving analysis documents.
# Session state persists across page reloads via app.storage.user.

import logging

from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from core.claude_cli import run_claude, sanitise_input
from knowledge import store
from nicegui import app, ui

from .theme import theme

log = logging.getLogger(__name__)

# Maximum article content chars to include in the prompt context.
_MAX_ARTICLE_CONTEXT = 8_000

# Directory where Claude writes research output documents.
_OUTPUT_DIR = Path("data/research_output")

# Storage key for persisting research session state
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
        # UI elements — assigned in build(), never None after construction
        self._input: ui.textarea
        self._send_btn: ui.button
        self._context_card: ui.card
        self._context_title: ui.label
        self._context_url: ui.label
        self._empty_state: ui.column
        self._message_container: ui.column
        self._doc_container: ui.column

    @property
    def _state(self) -> dict:
        """Per-user persistent state via app.storage.user.

        TODO: Move to sessions.db for durability and Datasette access.
        """
        if _STORAGE_KEY not in app.storage.user:
            app.storage.user[_STORAGE_KEY] = {
                "messages": [],
                "session_id": None,
                "article_id": None,
                "last_doc": None,
            }
        return app.storage.user[_STORAGE_KEY]

    def build(self) -> "ResearchPanel":
        """Build the research panel UI."""
        _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        with ui.column().classes("w-full q-px-md q-pb-md q-pt-sm"):
            # Article context card — compact
            self._context_card = ui.card().classes("w-full q-pa-sm")
            with self._context_card:
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    ui.icon("article", size="sm").classes("text-grey-6")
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
                            " white-space: nowrap; max-width: 200px"
                        )
                    )
                    ui.button(icon="close", on_click=self._clear_context).props(
                        "flat round dense size=xs"
                    )

            # Empty state
            self._empty_state = ui.column().classes("w-full items-center q-py-lg gap-2")
            with self._empty_state:
                ui.icon("science", size="3rem").classes("text-grey-6")
                ui.label("No articles fetched yet.").classes(
                    "text-body2 text-grey text-center"
                )

            # Message area (chat bubbles)
            self._message_container = ui.column().classes("w-full gap-3 q-pa-sm")

            # Document viewer — renders markdown files written by Claude
            self._doc_container = ui.column().classes("w-full q-pa-none")

            # Input area
            with ui.row().classes("w-full items-end gap-2 q-pt-sm"):
                self._input = (
                    ui.textarea(placeholder="Ask about this article...")
                    .classes("flex-1")
                    .props("outlined dense autogrow rows=1 disable")
                )
                self._send_btn = ui.button(icon="send").props(
                    "flat round dense disable"
                )

            # Wire events
            self._input.on(
                "keydown.enter",
                self._on_send,
                js_handler="(e) => { if (e.shiftKey) return; e.preventDefault(); emit(); }",
            )
            self._send_btn.on("click", self._on_send)

        # Load article, restore session, render last doc
        self._load_latest_article()
        self._restore_messages()
        self._render_last_doc()

        # Poll for new articles every 30 seconds
        ui.timer(30.0, self._load_latest_article)

        return self

    def _load_latest_article(self) -> None:
        """Load the most recent article from raw_store.db."""
        try:
            contents = store.get_contents(since=date.today())
            articles = [
                c for c in contents if c.scrape_status != "pending" and c.content_md
            ]
        except Exception:
            log.debug("research: failed to query store", exc_info=True)
            articles = []

        if not articles:
            try:
                recent = store.get_contents(scrape_status="full")
                articles = [c for c in recent if c.content_md][-5:]
            except Exception:
                articles = []

        if articles:
            latest = articles[-1]
            if self._state.get("article_id") != latest.content_id:
                self._state["session_id"] = None
                self._state["messages"] = []
                self._state["article_id"] = latest.content_id
                self._state["last_doc"] = None
                self._message_container.clear()
                self._doc_container.clear()
            self._selected_article = latest
            self._update_context_ui()

    def _restore_messages(self) -> None:
        """Restore chat messages from persistent storage after page reload."""
        messages = self._state.get("messages", [])
        if not messages:
            return
        self._message_container.clear()
        with self._message_container:
            for msg in messages:
                if msg["role"] == "user":
                    ui.chat_message(text=msg["text"], name="You", sent=True).props(
                        f"bg-color={theme.component('chat_user_bg')} text-color={theme.component('chat_user_text')}"
                    )
                else:
                    ui.chat_message(text=msg["text"], name="Claude").props(
                        f"bg-color={theme.component('chat_assistant_bg')} text-color={theme.component('chat_assistant_text')}"
                    )

    def _render_last_doc(self) -> None:
        """Render the last document written by Claude."""
        doc_path = self._state.get("last_doc")
        if not doc_path:
            return
        path = Path(doc_path)
        if not path.exists():
            return
        self._render_doc(path)

    def _render_doc(self, path: Path) -> None:
        """Render a markdown document in a collapsible expansion panel."""
        content = path.read_text()
        self._doc_container.clear()
        with self._doc_container:
            with ui.expansion(path.name, icon="description", value=False).classes(
                "w-full"
            ).props("dense header-class=text-caption"):
                with ui.card().classes("w-full q-pa-md").props("flat bordered"):
                    ui.markdown(content).classes("w-full")

    def _find_new_doc(self) -> Path | None:
        """Check if Claude wrote a new document to the output directory."""
        if not _OUTPUT_DIR.exists():
            return None
        files = sorted(_OUTPUT_DIR.glob("*.md"), key=lambda f: f.stat().st_mtime)
        if not files:
            return None
        latest = files[-1]
        last_known = self._state.get("last_doc")
        if last_known and str(latest) == last_known:
            return None  # Same file as before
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

    def _clear_context(self) -> None:
        """Clear the article context and reset the panel."""
        self._selected_article = None
        self._state["messages"] = []
        self._state["session_id"] = None
        self._state["article_id"] = None
        self._state["last_doc"] = None
        self._message_container.clear()
        self._doc_container.clear()
        self._update_context_ui()

    async def _on_send(self) -> None:
        """Handle user submitting a question."""
        if self._processing or not self._selected_article:
            return
        text = self._input.value.strip()
        if not text:
            return

        text = sanitise_input(text)
        self._input.set_value("")

        # Add user message
        self._state["messages"].append({"role": "user", "text": text})
        with self._message_container:
            ui.chat_message(text=text, name="You", sent=True).props(
                f"bg-color={theme.component('chat_user_bg')} text-color={theme.component('chat_user_text')}"
            )

        # Show loading
        self._processing = True
        self._input.props(add="disable")
        self._send_btn.props(add="disable")

        with self._message_container:
            spinner_msg = ui.chat_message(name="Claude").props(
                f"bg-color={theme.component('chat_assistant_bg')} text-color={theme.component('chat_assistant_text')}"
            )
            with spinner_msg:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner(size="sm")
                    ui.label("Researching...")

        self._scroll_to_bottom()

        try:
            article = self._selected_article
            article_content = (article.content_md or "")[:_MAX_ARTICLE_CONTEXT]

            session_id = self._state.get("session_id")
            if session_id:
                prompt = text
            else:
                prompt = (
                    f"Article context:\n"
                    f"Title: {article.title}\n"
                    f"URL: {article.url}\n\n"
                    f"{article_content}\n\n"
                    f"---\n"
                    f"Question: {text}"
                )

            try:
                response = await run_claude(
                    prompt,
                    resume_session=session_id,
                    allowed_tools=_RESEARCH_TOOLS,
                    denied_tools=_RESEARCH_DENIED,
                    system_prompt=_SYSTEM_PROMPT,
                    permission_mode=_PERMISSION_MODE,
                )
            except RuntimeError as exc:
                if "No conversation found" in str(exc) and session_id:
                    log.warning(
                        "research: stale session %s, starting fresh", session_id
                    )
                    self._state["session_id"] = None
                    prompt = (
                        f"Article context:\n"
                        f"Title: {article.title}\n"
                        f"URL: {article.url}\n\n"
                        f"{article_content}\n\n"
                        f"---\n"
                        f"Question: {text}"
                    )
                    response = await run_claude(
                        prompt,
                        allowed_tools=_RESEARCH_TOOLS,
                        denied_tools=_RESEARCH_DENIED,
                        system_prompt=_SYSTEM_PROMPT,
                        permission_mode=_PERMISSION_MODE,
                    )
                else:
                    raise

            result = response.get("result", "")
            new_session_id = response.get("session_id")
            if new_session_id:
                self._state["session_id"] = new_session_id

            # Remove spinner, add short summary in chat
            spinner_msg.delete()
            self._state["messages"].append({"role": "claude", "text": result})
            with self._message_container:
                ui.chat_message(text=result, name="Claude").props(
                    f"bg-color={theme.component('chat_assistant_bg')} text-color={theme.component('chat_assistant_text')}"
                )

            # Check if Claude wrote a document
            new_doc = self._find_new_doc()
            if new_doc:
                self._state["last_doc"] = str(new_doc)
                self._render_doc(new_doc)
                log.info("research: document written — %s", new_doc)

            # Save to notes silently
            self._save_to_notes(text, result)

        except Exception as exc:
            spinner_msg.delete()
            log.error("research: Claude CLI failed — %s", exc)
            with self._message_container:
                ui.chat_message(
                    text="Something went wrong. Please try again.",
                    name="Claude",
                ).props(
                    f"bg-color={theme.component('chat_error_bg')} text-color={theme.component('chat_error_text')}"
                )

        finally:
            self._processing = False
            if self._selected_article:
                self._input.props(remove="disable")
                self._send_btn.props(remove="disable")
            self._scroll_to_bottom()

    def _save_to_notes(self, question: str, result: str) -> None:
        """Save the research result to notes."""
        from core.notes import save_note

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

    def _scroll_to_bottom(self) -> None:
        """Scroll the page to the bottom so the latest message is visible."""
        ui.run_javascript(
            "window.scrollTo({top: document.body.scrollHeight, behavior: 'smooth'})"
        )


def build_research_panel() -> ResearchPanel:
    """Build and return the research panel. Called from page.py."""
    return ResearchPanel().build()
