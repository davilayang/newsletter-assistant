# src/frontend/research.py
# Research panel — text chat with Claude Code CLI about articles.

import logging

from pathlib import Path
from urllib.parse import urlparse

from core.claude_cli import run_claude, sanitise_input
from nicegui import run, ui

log = logging.getLogger(__name__)

_CONTEXT_FILE = Path("data/research_context/current_article.md")


def _read_article_context() -> tuple[str, str, str] | None:
    """Read current article context file.

    Returns (title, url, content) or None if file doesn't exist.
    The file format is: line 0 = "# title", line 1 = url, line 2+ = content.
    """
    if not _CONTEXT_FILE.exists():
        return None
    text = _CONTEXT_FILE.read_text()
    lines = text.strip().split("\n", 2)
    title = lines[0].lstrip("# ").strip() if lines else "Untitled"
    url = lines[1].strip() if len(lines) > 1 else ""
    content = lines[2] if len(lines) > 2 else ""

    # If title is a URL (write_article_context fallback), extract hostname
    if title.startswith("http"):
        parsed = urlparse(title)
        title = parsed.hostname or title

    return title, url, content


class ResearchPanel:
    """Manages the research tab UI and Claude CLI interaction."""

    def __init__(self) -> None:
        self._messages: list[dict] = []
        self._session_id: str | None = None
        self._processing = False
        # UI elements — assigned in build(), never None after construction
        self._scroll: ui.scroll_area
        self._input: ui.textarea
        self._send_btn: ui.button
        self._context_card: ui.card
        self._context_title: ui.label
        self._context_url: ui.label
        self._empty_state: ui.column
        self._message_container: ui.column

    def build(self) -> "ResearchPanel":
        """Build the research panel UI."""
        with ui.column().classes("w-full q-px-md q-pb-md").style(
            "height: calc(100vh - 160px); display: flex; flex-direction: column"
        ):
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
            self._empty_state = ui.column().classes(
                "w-full items-center q-py-lg gap-2 flex-grow"
            )
            with self._empty_state:
                ui.icon("science", size="3rem").classes("text-grey-6")
                ui.label("Ask the voice agent to read an article first.").classes(
                    "text-body2 text-grey text-center"
                )

            # Message area — scrollable, takes remaining space
            self._scroll = ui.scroll_area().classes("w-full").style("flex: 1")
            with self._scroll:
                self._message_container = ui.column().classes("w-full gap-3 q-pa-sm")

            # Input area — pinned at bottom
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

        # Check for existing context
        self._refresh_context()

        # Poll for new article context every 10 seconds
        ui.timer(10.0, self._refresh_context)

        return self

    def _refresh_context(self) -> None:
        """Check if article context file exists and update the UI."""
        ctx = _read_article_context()
        if ctx:
            title, url, _ = ctx
            self._context_title.set_text(title)
            # Show just the hostname
            hostname = urlparse(url).hostname or url
            self._context_url.set_text(hostname)
            self._context_card.set_visibility(True)
            self._empty_state.set_visibility(False)
            self._scroll.set_visibility(True)
            self._input.props(remove="disable")
            self._send_btn.props(remove="disable")
        else:
            self._context_card.set_visibility(False)
            self._empty_state.set_visibility(True)
            self._scroll.set_visibility(False)
            self._input.props(add="disable")
            self._send_btn.props(add="disable")

    def _clear_context(self) -> None:
        """Clear the article context and reset the panel."""
        if _CONTEXT_FILE.exists():
            _CONTEXT_FILE.unlink()
        self._messages.clear()
        self._session_id = None
        self._message_container.clear()
        self._refresh_context()

    async def _on_send(self) -> None:
        """Handle user submitting a question."""
        if self._processing:
            return
        text = self._input.value.strip()
        if not text:
            return

        text = sanitise_input(text)
        self._input.set_value("")

        # Add user message
        self._messages.append({"role": "user", "text": text})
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
                "bg-color=blue-grey-2 text-color=blue-grey-10"
            )
            with spinner_msg:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner(size="sm")
                    ui.label("Researching...")

        self._scroll_to_bottom()

        try:
            # Build prompt — first message includes context file path
            if self._session_id:
                prompt = text
            else:
                prompt = (
                    f"Read the article at {_CONTEXT_FILE} for context, "
                    f"then answer: {text}"
                )

            response = await run.io_bound(
                self._run_claude_sync, prompt, self._session_id
            )

            result = response.get("result", "")
            session_id = response.get("session_id")
            if session_id:
                self._session_id = session_id

            # Remove spinner, add response
            spinner_msg.delete()
            self._messages.append({"role": "claude", "text": result})
            with self._message_container:
                with ui.chat_message(name="Claude").props(
                    "bg-color=blue-grey-2 text-color=blue-grey-10"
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
            ctx = _read_article_context()
            if ctx:
                self._input.props(remove="disable")
                self._send_btn.props(remove="disable")
            self._scroll_to_bottom()

    def _run_claude_sync(self, prompt: str, session_id: str | None) -> dict:
        """Synchronous wrapper for run_claude (called via run.io_bound)."""
        import asyncio

        return asyncio.run(
            run_claude(
                prompt,
                resume_session=session_id,
            )
        )

    def _save_to_notes(self, question: str, result: str) -> None:
        """Save the research result to notes."""
        from core.notes import save_note

        ctx = _read_article_context()
        title = ctx[0] if ctx else "Research"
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
        """Scroll the message area to the bottom."""
        if self._scroll:
            self._scroll.scroll_to(percent=1.0)


def build_research_panel() -> ResearchPanel:
    """Build and return the research panel. Called from page.py."""
    return ResearchPanel().build()
