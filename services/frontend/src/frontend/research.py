# src/frontend/research.py
# Research panel — text chat with Claude Code CLI about articles.
#
# Context comes from raw_store.db (most recent fetched article).
# Claude has Read/Glob/Grep access to the codebase for analysis.

import logging

from datetime import date
from urllib.parse import urlparse

from core.claude_cli import run_claude, sanitise_input
from knowledge import store
from nicegui import app, ui

log = logging.getLogger(__name__)

# Maximum article content chars to include in the prompt context.
_MAX_ARTICLE_CONTEXT = 8_000


_STORAGE_KEY = "research_panel"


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

    @property
    def _state(self) -> dict:
        """Per-user persistent state via app.storage.user.

        Stores messages and Claude session_id across page reloads.
        TODO: Move to sessions.db for durability and Datasette access.
        """
        if _STORAGE_KEY not in app.storage.user:
            app.storage.user[_STORAGE_KEY] = {
                "messages": [],
                "session_id": None,
                "article_id": None,
            }
        return app.storage.user[_STORAGE_KEY]

    def build(self) -> "ResearchPanel":
        """Build the research panel UI."""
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

            # Message area
            self._message_container = ui.column().classes("w-full gap-3 q-pa-sm")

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

        # Load most recent article from DB and restore session
        self._load_latest_article()
        self._restore_messages()

        # Poll for new articles every 30 seconds
        ui.timer(30.0, self._load_latest_article)

        return self

    def _load_latest_article(self) -> None:
        """Load the most recent article from raw_store.db."""
        try:
            contents = store.get_contents(since=date.today())
            # Filter to articles with actual content
            articles = [
                c for c in contents if c.scrape_status != "pending" and c.content_md
            ]
        except Exception:
            log.debug("research: failed to query store", exc_info=True)
            articles = []

        if not articles:
            # No articles today — get recent with scrape_status filter
            # to avoid loading entire table into memory
            try:
                recent = store.get_contents(scrape_status="full")
                articles = [c for c in recent if c.content_md][-5:]
            except Exception:
                articles = []

        if articles:
            latest = articles[-1]
            # If article changed, reset Claude session
            if self._state.get("article_id") != latest.content_id:
                self._state["session_id"] = None
                self._state["messages"] = []
                self._state["article_id"] = latest.content_id
                self._message_container.clear()
            self._selected_article = latest
            self._update_context_ui()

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
                        "bg-color=teal-2 text-color=teal-10"
                    )
                else:
                    with ui.chat_message(name="Claude").props(
                        "bg-color=deep-orange-1 text-color=black"
                    ):
                        ui.markdown(msg["text"]).classes("w-full")

    def _clear_context(self) -> None:
        """Clear the article context and reset the panel."""
        self._selected_article = None
        self._state["messages"] = []
        self._state["session_id"] = None
        self._state["article_id"] = None
        self._message_container.clear()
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
                "bg-color=teal-2 text-color=teal-10"
            )

        # Show loading
        self._processing = True
        self._input.props(add="disable")
        self._send_btn.props(add="disable")

        with self._message_container:
            spinner_msg = ui.chat_message(name="Claude").props(
                "bg-color=deep-orange-1 text-color=black"
            )
            with spinner_msg:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner(size="sm")
                    ui.label("Researching...")

        self._scroll_to_bottom()

        try:
            article = self._selected_article
            article_content = (article.content_md or "")[:_MAX_ARTICLE_CONTEXT]

            # First message includes article context inline.
            # Follow-ups use --resume so Claude already has context.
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

            # run_claude is async (create_subprocess_exec) — await directly,
            # no need for run.io_bound wrapper.
            response = await run_claude(prompt, resume_session=session_id)

            result = response.get("result", "")
            new_session_id = response.get("session_id")
            if new_session_id:
                self._state["session_id"] = new_session_id

            # Remove spinner, add response
            spinner_msg.delete()
            self._state["messages"].append({"role": "claude", "text": result})
            with self._message_container:
                with ui.chat_message(name="Claude").props(
                    "bg-color=deep-orange-1 text-color=black"
                ):
                    ui.markdown(result).classes("w-full")

            # Save to notes silently
            self._save_to_notes(text, result)

        except Exception as exc:
            spinner_msg.delete()
            log.error("research: Claude CLI failed — %s", exc)
            with self._message_container:
                ui.chat_message(text=f"Error: {exc}", name="Claude").props(
                    "bg-color=red-2 text-color=red-10"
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
