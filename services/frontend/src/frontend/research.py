# src/frontend/research.py
# Research panel — text chat with Claude CLI or Gemini CLI.
#
# Users select context via a picker dialog:
#   - Articles from raw_store.db (written to files for the CLI to Read)
#   - Codebases from data/codebases/ (passed as --add-dir / --include-directories)
# The CLI has Read/Glob/Grep access to the working directory + added dirs,
# and Write access to data/research_output/ for analysis documents.
# Sessions, messages, contexts, and documents persist in research.db.
# Provider (gemini/claude) is toggled via UI and persisted in browser storage.

import asyncio
import json
import logging
import time

from dataclasses import dataclass, field
from pathlib import Path
from typing import Self
from urllib.parse import urlparse

from core.claude_cli import run_claude_streaming, sanitise_input
from core.config import settings
from core.gemini_cli import build_policy_file, run_gemini_streaming
from knowledge import (
    research_store,
    store,
)  # type annotations only (ContextRow, ContentRow)
from nicegui import app, run, ui

from . import data
from .prompt import build_gemini_system_prompt, build_prompt, build_system_prompt
from .theme import theme
from .ui_helpers import (
    ENTER_TO_SEND_JS,
    MARKDOWN_EXTRAS,
    add_chat_message,
    scroll_to_bottom,
)

log = logging.getLogger(__name__)

# Directory where Claude writes research output documents.
_OUTPUT_DIR = settings.paths.research_output

# Directory where article context files are written for Claude to Read.
_CONTEXT_DIR = settings.paths.research_context

# Browser storage key — only stores pointer to active DB session.
_STORAGE_KEY = "research_panel"

# Tools granted to Claude for research — read codebase + write new files.
_RESEARCH_TOOLS = ["Read", "Glob", "Grep", "Write"]
_RESEARCH_DENIED = ["Bash", "Edit"]
_PERMISSION_MODE = "acceptEdits"


# Token warning threshold — warn when total context exceeds this many chars.
# ~200K chars ≈ 50K tokens. No hard cap — user decides.
_TOKEN_WARN_CHARS = 200_000

# Max articles to load in picker dialog
_PICKER_ARTICLE_LIMIT = 50


# ── Stream resilience ───────────────────────────────────────────────────────
# Survives page refresh within the same server process.
# JSONL files in _STREAM_DIR are crash-recovery backup only.

_STREAM_DIR = settings.paths.research_streams

# Max age (seconds) for orphan stream files without a _done sentinel.
_ORPHAN_TIMEOUT = 600  # 10 minutes


@dataclass
class StreamState:
    """In-memory state for a running or recently completed research stream."""

    proc: asyncio.subprocess.Process
    provider: str
    session_id: str
    events: list[dict] = field(default_factory=list)
    result: str | None = None
    usage: dict | None = None
    cli_session: str | None = None
    error: str | None = None
    jsonl_path: Path | None = None


# Single-worker assumption: NiceGUI runs one event loop.
# Maps research_session_id → StreamState.
_active: dict[str, StreamState] = {}


# ── Icon helpers ─────────────────────────────────────────────────────────────

_CONTEXT_ICONS = {
    "article": "article",
    "codebase": "folder",
    "text": "notes",
}


class ResearchPanel:
    """Manages the research tab UI and Claude CLI interaction."""

    def __init__(self) -> None:
        self._processing = False
        self._session_id: str | None = None
        self._provider: str = "gemini"  # "claude" or "gemini"
        self._seen_context_ids: set[int] = set()
        self._current_proc: asyncio.subprocess.Process | None = None
        self._cancel_requested = False
        self._web_research = False
        # UI elements — assigned in build(), never None after construction
        self._input: ui.textarea
        self._send_btn: ui.button
        self._provider_toggle: ui.toggle
        self._context_container: ui.column
        self._context_items_col: ui.column
        self._context_empty: ui.column
        self._token_warning: ui.row
        self._empty_state: ui.column
        self._message_container: ui.column
        self._doc_container: ui.column

    def _get_session_id(self) -> str | None:
        """Get the active research session ID from browser storage."""
        state = app.storage.user.get(_STORAGE_KEY, {})
        return state.get("research_session_id")

    def _get_provider(self) -> str:
        """Get the saved provider from browser storage."""
        state = app.storage.user.get(_STORAGE_KEY, {})
        return state.get("provider", "gemini")

    def _set_session_id(self, research_session_id: str | None) -> None:
        """Store the active research session ID in browser storage (merge)."""
        existing = app.storage.user.get(_STORAGE_KEY, {})
        app.storage.user[_STORAGE_KEY] = {
            **existing,
            "research_session_id": research_session_id,
        }
        self._session_id = research_session_id
        self._seen_context_ids.clear()

    def _set_provider(self, provider: str) -> None:
        """Switch provider and force a new session."""
        self._provider = provider
        existing = app.storage.user.get(_STORAGE_KEY, {})
        app.storage.user[_STORAGE_KEY] = {**existing, "provider": provider}

    _USAGE_KEY = "research_usage"
    _MAX_USAGE_SESSIONS = 20

    def _save_usage(self, message_id: int, usage: dict) -> None:
        """Persist usage stats for a message in browser storage.

        Scoped under session ID to avoid unbounded growth. Old sessions
        are pruned when the count exceeds _MAX_USAGE_SESSIONS.
        """
        if not self._session_id:
            return
        store = app.storage.user.get(self._USAGE_KEY, {})
        session_usage = store.get(self._session_id, {})
        session_usage[str(message_id)] = usage
        store[self._session_id] = session_usage
        # Prune oldest sessions if over limit
        if len(store) > self._MAX_USAGE_SESSIONS:
            keys = list(store.keys())
            for k in keys[: len(keys) - self._MAX_USAGE_SESSIONS]:
                del store[k]
        app.storage.user[self._USAGE_KEY] = store

    def _get_usage(self, message_id: int) -> dict | None:
        """Get stored usage stats for a message from browser storage."""
        if not self._session_id:
            return None
        store = app.storage.user.get(self._USAGE_KEY, {})
        session_usage = store.get(self._session_id, {})
        return session_usage.get(str(message_id))

    def build(self) -> Self:
        """Build the research panel UI."""
        _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        _CONTEXT_DIR.mkdir(parents=True, exist_ok=True)
        _STREAM_DIR.mkdir(parents=True, exist_ok=True)

        with ui.column().classes("w-full q-px-md q-pb-md q-pt-sm gap-3"):
            # ── Single card: context zone + chat ─────────────────────
            with ui.card().classes("w-full content-card q-pa-none"):
                # Context zone — inset header inside the card
                self._context_container = ui.column().classes("w-full gap-1 q-pa-sm")
                with self._context_container:
                    with ui.row().classes("w-full items-center"):
                        ui.icon("attach_file", size="xs").classes("text-grey")
                        ui.label("Context").classes(
                            "text-overline text-weight-bold text-grey q-ml-xs"
                        )
                        ui.space()
                        self._provider_toggle = (
                            ui.toggle(
                                {
                                    "gemini": "Gemini",
                                    "claude": "Claude",
                                },
                                value=self._provider,
                                on_change=self._handle_provider_toggle,
                            )
                            .props("dense no-caps size=sm toggle-color=secondary")
                            .classes("research-provider-toggle")
                        )
                        with self._provider_toggle:
                            self._toggle_tooltip = ui.tooltip("")
                            self._toggle_tooltip.set_visibility(False)
                        ui.button(
                            "Add context",
                            icon="add",
                            on_click=self._open_picker,
                        ).props("flat dense size=sm no-caps color=secondary")
                        ui.button(
                            icon="add_circle_outline",
                            on_click=self._new_session,
                        ).props(
                            f"flat round dense size=sm color={theme.component('btn_fetch')}"
                        ).tooltip(
                            "New session"
                        )

                    # Context items (populated dynamically)
                    self._context_items_col = (
                        ui.column()
                        .classes("w-full gap-1")
                        .style("max-height: 200px; overflow-y: auto")
                    )

                    # Empty state for context
                    self._context_empty = ui.column().classes(
                        "w-full items-center q-py-xs gap-1"
                    )
                    with self._context_empty:
                        ui.label("Select content to start researching").classes(
                            "text-caption text-center text-grey"
                        )

                    # Token warning (hidden by default)
                    self._token_warning = (
                        ui.row()
                        .classes("w-full items-center gap-1 q-pa-xs")
                        .style(
                            "background: var(--clr-warning-bg, #fff3cd);"
                            " border-radius: 4px"
                        )
                    )
                    self._token_warning.set_visibility(False)
                    with self._token_warning:
                        ui.icon("warning", size="xs").style(
                            "color: var(--clr-warning, #856404)"
                        )
                        self._token_label = ui.label("").classes("text-caption")

                # Separator between context and chat
                ui.separator().classes("separator-subtle")

                # Chat area
                with ui.column().classes("w-full q-pa-sm gap-2"):
                    # Empty state (shown when no messages yet)
                    self._empty_state = ui.column().classes(
                        "w-full items-center q-py-lg gap-2"
                    )
                    with self._empty_state:
                        ui.icon("science", size="3rem").style(
                            "color: var(--clr-accent); opacity: 0.5"
                        )
                        ui.label("Add context, then ask a question.").classes(
                            "text-body2 text-center text-grey"
                        )

                    # Message area (chat bubbles) — scrollable
                    self._message_container = (
                        ui.column()
                        .classes("w-full gap-2 q-pa-sm research-chat-scroll")
                        .style(
                            "overflow-y: auto; overflow-x: hidden; max-height: 60dvh"
                        )
                    )

                    # Input area
                    with ui.row().classes("w-full items-end gap-2"):
                        self._input = (
                            ui.textarea(placeholder="Ask about your context...")
                            .classes("flex-1")
                            .props("outlined dense autogrow rows=1 max-rows=6 disable")
                        )
                        self._web_btn = (
                            ui.button(icon="travel_explore")
                            .props("flat round dense disable color=grey-6")
                            .tooltip("Enable web search")
                            .on("click", self._toggle_web_research)
                        )
                        self._send_btn = (
                            ui.button(icon="send")
                            .props("flat round dense disable color=accent")
                            .classes("chat-send-btn")
                        )

            # Document viewer — separate card below chat
            self._doc_container = ui.column().classes(
                "w-full q-pa-none research-doc-expansion"
            )

            # Wire events
            self._input.on(
                "keydown.enter",
                self._on_send,
                js_handler=ENTER_TO_SEND_JS,
            )
            self._send_btn.on("click", self._on_send)

        # Load session + provider from browser storage, restore UI
        self._session_id = self._get_session_id()
        self._provider = self._get_provider()
        # Update toggle without triggering on_change by setting value directly
        self._provider_toggle.value = self._provider
        self._provider_toggle.update()
        ui.timer(0, self._init_async, once=True)

        return self

    # ── Initialisation ───────────────────────────────────────────────────────

    async def _init_async(self) -> None:
        """Async initialisation — loads contexts, messages, and docs from DB."""
        await self._restore_contexts()
        await self._restore_messages()
        await self._render_docs()
        await self._update_input_state()

        # Check for active/completed stream from a previous page load
        if self._session_id:
            await self._reconnect_stream(self._session_id)

    async def _reconnect_stream(self, sid: str) -> None:
        """Reconnect to an in-flight or completed background stream.

        Resilient to client disconnection (e.g. mobile app backgrounded):
        - DB writes always complete — NiceGUI does not cancel in-flight coroutines
        - UI updates guarded by element.is_deleted (NiceGUI public API)
        - State cleanup runs unconditionally in a finally block
        - set_text() on deleted elements is a safe no-op (NiceGUI internal check)
        """
        state = _active.get(sid)
        if not state:
            return

        provider_name = state.provider.capitalize()

        # Case 1: Stream completed while page was disconnected
        if state.result is not None:
            await self._persist_stream_result(sid, state, provider_name)
            _active.pop(sid, None)
            return

        # Case 2: Stream errored while page was disconnected
        if state.error:
            await data.add_research_message(sid, "error", state.error)
            if not self._message_container.is_deleted:
                try:
                    add_chat_message(
                        "error",
                        state.error,
                        container=self._message_container,
                        name=provider_name,
                    )
                except RuntimeError:
                    pass
            _active.pop(sid, None)
            return

        # Case 3: Stream still running — show spinner and poll
        self._processing = True
        self._current_proc = state.proc
        self._input.props(add="disable")
        self._send_btn.props(add="disable loading")
        self._lock_provider_toggle()

        # Find latest status from buffered events
        last_status = "Resuming..."
        for event in reversed(state.events):
            ev_type = event.get("type", "")
            if state.provider == "claude" and ev_type == "assistant":
                msg = event.get("message", {})
                for block in msg.get("content", []):
                    if block.get("type") == "tool_use":
                        last_status = self._tool_label(
                            block.get("name", ""), block.get("input", {})
                        )
                        break
                    elif block.get("type") == "text":
                        last_status = "Generating response..."
                        break
                if last_status != "Resuming...":
                    break
            elif state.provider == "gemini":
                if ev_type == "tool_use":
                    last_status = self._tool_label(
                        event.get("tool_name", ""), event.get("parameters", {})
                    )
                    break
                elif ev_type == "message" and event.get("role") == "assistant":
                    last_status = "Generating response..."
                    break

        # Build spinner UI — guard against already-deleted container
        spinner_msg = None
        status_label = None
        if not self._message_container.is_deleted:
            try:
                with self._message_container:
                    spinner_msg = ui.chat_message(name=provider_name).classes(
                        "chat-msg-streaming"
                    )
                    with spinner_msg:
                        with ui.row().classes("items-center gap-3").props(
                            'role="status" aria-live="polite"'
                        ):
                            ui.spinner(size="sm")
                            status_label = ui.label(last_status)
                            ui.button(
                                icon="close", on_click=self._cancel_research
                            ).props(
                                'flat round dense size=xs aria-label="Cancel research"'
                            ).style(
                                "color: var(--clr-destructive)"
                            ).tooltip(
                                "Cancel"
                            )
                self._scroll_to_bottom()
            except RuntimeError:
                spinner_msg = None
                status_label = None

        # Poll state for updates
        try:
            seen_count = len(state.events)
            while state.result is None and state.error is None:
                while seen_count < len(state.events):
                    event = state.events[seen_count]
                    seen_count += 1
                    ev_type = event.get("type", "")
                    # set_text is safe on deleted elements (NiceGUI no-ops)
                    if state.provider == "claude" and ev_type == "assistant":
                        msg = event.get("message", {})
                        for block in msg.get("content", []):
                            if block.get("type") == "tool_use" and status_label:
                                status_label.set_text(
                                    self._tool_label(
                                        block.get("name", ""),
                                        block.get("input", {}),
                                    )
                                )
                            elif block.get("type") == "text" and status_label:
                                status_label.set_text("Generating response...")
                    elif state.provider == "gemini":
                        if ev_type == "tool_use" and status_label:
                            status_label.set_text(
                                self._tool_label(
                                    event.get("tool_name", ""),
                                    event.get("parameters", {}),
                                )
                            )
                        elif (
                            ev_type == "message"
                            and event.get("role") == "assistant"
                            and status_label
                        ):
                            status_label.set_text("Generating response...")

                if self._cancel_requested:
                    if state.proc and state.proc.returncode is None:
                        state.proc.kill()
                    break

                await asyncio.sleep(0.1)

            # ── Post-loop: persist results (DB always, UI if alive) ──────
            if spinner_msg and not spinner_msg.is_deleted:
                try:
                    spinner_msg.delete()
                except RuntimeError:
                    pass

            if self._cancel_requested:
                await data.add_research_message(sid, "error", "Research cancelled.")
                if not self._message_container.is_deleted:
                    try:
                        add_chat_message(
                            "error",
                            "Research cancelled.",
                            container=self._message_container,
                            name=provider_name,
                        )
                    except RuntimeError:
                        pass
            elif state.error:
                await data.add_research_message(sid, "error", state.error)
                if not self._message_container.is_deleted:
                    try:
                        add_chat_message(
                            "error",
                            state.error,
                            container=self._message_container,
                            name=provider_name,
                        )
                    except RuntimeError:
                        pass
            elif state.result:
                await self._persist_stream_result(sid, state, provider_name)
        finally:
            # Unconditional cleanup — always runs even on disconnect
            _active.pop(sid, None)
            self._processing = False
            self._current_proc = None
            self._cancel_requested = False
            if not self._send_btn.is_deleted:
                try:
                    self._send_btn.props(remove="loading")
                    await self._update_input_state()
                    self._scroll_to_bottom()
                except RuntimeError:
                    pass

    async def _persist_stream_result(
        self, sid: str, state: StreamState, provider_name: str
    ) -> None:
        """Persist a completed stream result to DB and render in UI.

        DB writes always succeed even if the client disconnected.
        UI rendering is guarded by is_deleted checks.
        """
        result = state.result or ""

        # ── DB writes (always run, no UI dependency) ─────────────────────
        if state.cli_session:
            await data.update_research_session(sid, claude_session=state.cli_session)

        document_id = None
        doc_title = None
        doc_content = None
        new_doc = await self._find_new_doc()
        if new_doc:
            try:
                doc_content = new_doc.read_text()
            except FileNotFoundError:
                pass
            else:
                for line in doc_content.splitlines():
                    if line.startswith("# "):
                        doc_title = line[2:].strip()
                        break
                document_id = await data.add_research_document(
                    sid, str(new_doc), doc_content, title=doc_title
                )

        msg_id = await data.add_research_message(
            sid, "assistant", result, document_id=document_id
        )

        # Clean up JSONL file
        if state.jsonl_path and state.jsonl_path.exists():
            try:
                state.jsonl_path.unlink()
            except OSError:
                pass

        # ── UI rendering (skip if client disconnected) ───────────────────
        if self._message_container.is_deleted:
            return
        try:
            if doc_content is not None and new_doc is not None:
                self._append_doc_panel(doc_title or new_doc.name, doc_content)
            bubble = add_chat_message(
                "claude",
                result,
                container=self._message_container,
                name=provider_name,
            )
            if state.usage:
                self._save_usage(msg_id, state.usage)
                self._render_usage_label(state.usage, bubble)
        except RuntimeError:
            pass  # Client torn down between is_deleted check and UI call

    # ── Context management ───────────────────────────────────────────────────

    async def _restore_contexts(self) -> None:
        """Restore context cards from DB after page reload."""
        if not self._session_id:
            return
        contexts = await data.get_research_contexts(self._session_id)
        if not contexts:
            return
        self._context_empty.set_visibility(False)
        self._context_items_col.clear()
        with self._context_items_col:
            for ctx in contexts:
                self._build_context_card(ctx)
        self._update_token_warning(contexts)
        await self._update_input_state(contexts=contexts)

    def _build_context_card(self, ctx: research_store.ContextRow) -> ui.row:
        """Build a single context item card."""
        icon_name = _CONTEXT_ICONS.get(ctx.context_type, "description")
        with ui.row().classes("w-full items-center no-wrap gap-2 q-pa-xs").style(
            "background: var(--clr-card); border-radius: 4px"
        ) as row:
            ui.icon(icon_name, size="xs").style("color: var(--clr-accent)")
            ui.label(ctx.title).classes("text-body2 flex-1 text-ellipsis").style(
                "min-width: 0"
            )
            if ctx.context_type == "article" and ctx.url:
                hostname = urlparse(ctx.url).hostname or ""
                ui.label(hostname).classes(
                    "text-caption text-grey text-ellipsis"
                ).style("max-width: 100px")

            async def remove(ctx_id: int = ctx.id) -> None:
                await data.remove_research_context(ctx_id)
                row.delete()
                ui.notify("Context removed", type="info")
                await self._refresh_context_state()

            ui.button(icon="close", on_click=remove).props(
                'flat round dense size=xs aria-label="Remove context"'
            ).style("color: var(--clr-destructive)")
        return row

    async def _refresh_context_state(self) -> None:
        """Update empty state and token warning after context change."""
        if not self._session_id:
            self._context_empty.set_visibility(True)
            return
        contexts = await data.get_research_contexts(self._session_id)
        self._context_empty.set_visibility(len(contexts) == 0)
        self._update_token_warning(contexts)
        await self._update_input_state(contexts=contexts)

    def _update_token_warning(self, contexts: list[research_store.ContextRow]) -> None:
        """Show/hide token warning based on estimated context size."""
        total_chars = 0
        for ctx in contexts:
            if ctx.context_type == "article":
                total_chars += 50_000  # assume full article
        if total_chars > _TOKEN_WARN_CHARS:
            est_tokens = total_chars // 4
            self._token_label.set_text(f"~{est_tokens // 1000}K tokens context")
            self._token_warning.set_visibility(True)
        else:
            self._token_warning.set_visibility(False)

    async def _update_input_state(
        self,
        contexts: list[research_store.ContextRow] | None = None,
    ) -> None:
        """Enable/disable input based on context state.

        Pass contexts to avoid a redundant DB fetch when the caller already has them.
        """
        has_context = False
        if self._session_id:
            if contexts is None:
                contexts = await data.get_research_contexts(self._session_id)
            has_context = len(contexts or []) > 0
            if not has_context:
                session = await data.get_research_session(self._session_id)
                has_context = bool(session and session.claude_session)
        if has_context:
            self._empty_state.set_visibility(False)
            self._message_container.set_visibility(True)
            self._input.props(remove="disable")
            self._send_btn.props(remove="disable")
            self._web_btn.props(remove="disable")
        else:
            self._empty_state.set_visibility(True)
            self._message_container.set_visibility(False)
            self._input.props(add="disable")
            self._send_btn.props(add="disable")
            self._web_btn.props(add="disable")

    # ── Context picker dialog ────────────────────────────────────────────────

    async def _open_picker(
        self,
    ) -> None:  # noqa: C901 — dialog builder is inherently complex
        """Open the context picker dialog with Articles and Codebases tabs."""
        from core.config import settings

        # Load articles
        try:
            all_articles = await data.get_contents(
                scrape_status="full", limit=_PICKER_ARTICLE_LIMIT
            )
            all_articles = [a for a in all_articles if a.content_md]
        except Exception:
            log.debug("research: failed to load articles for picker", exc_info=True)
            all_articles = []

        # Load codebases
        codebases_dir = settings.paths.codebases
        codebases: list[tuple[str, str]] = []  # (name, resolved_path)
        if codebases_dir.exists():
            for entry in sorted(codebases_dir.iterdir()):
                # Follow symlinks — user explicitly placed these entries
                real = entry.resolve()
                if not real.is_dir():
                    continue
                codebases.append((entry.name, str(real)))

        # Check if session has messages (codebases locked after first message)
        has_messages = False
        if self._session_id:
            msgs = await data.get_research_messages(self._session_id)
            has_messages = len(msgs) > 0

        # Get already-added context source_ids
        existing_ids: set[str] = set()
        if self._session_id:
            existing = await data.get_research_contexts(self._session_id)
            existing_ids = {c.source_id for c in existing if c.source_id}

        selected_articles: set[str] = set()
        selected_codebases: set[str] = set()
        article_map: dict[str, store.ContentRow] = {
            a.content_id: a for a in all_articles
        }

        with ui.dialog() as dlg, ui.card().style(
            "min-width: min(480px, 90vw); max-width: 640px; width: 100%"
        ):
            with ui.column().classes("w-full q-pa-md gap-0"):
                with ui.row().classes("w-full items-center justify-between q-mb-sm"):
                    ui.label("Add Context").classes("text-subtitle1")
                    ui.button(icon="close", on_click=dlg.close).props(
                        "flat round dense"
                    )

                # Tabs
                with ui.tabs().props("dense no-caps").classes(
                    "w-full q-mb-sm"
                ) as picker_tabs:
                    articles_tab = ui.tab("Articles", icon="article")
                    codebases_tab = ui.tab("Codebases", icon="folder")

                with ui.tab_panels(picker_tabs, value=articles_tab).classes(
                    "w-full"
                ).style("padding: 0"):
                    # ── Articles tab
                    with ui.tab_panel(articles_tab).style("padding: 0"):
                        search_input = (
                            ui.input(placeholder="Search by title...")
                            .classes("w-full q-mb-sm")
                            .props("outlined dense clearable")
                        )
                        with ui.scroll_area().classes("w-full").style(
                            "max-height: 40vh"
                        ):
                            articles_col = ui.column().classes("w-full gap-0")

                    # ── Codebases tab
                    with ui.tab_panel(codebases_tab).style("padding: 0"):
                        if has_messages:
                            with ui.column().classes(
                                "w-full items-center q-py-md gap-2"
                            ):
                                ui.icon("lock", size="2rem").classes("text-grey")
                                ui.label(
                                    "Codebases can only be added before "
                                    "the first message."
                                ).classes("text-caption text-center text-grey")
                                ui.label(
                                    "Start a new session to add codebases."
                                ).classes("text-caption text-center text-grey")
                        elif not codebases:
                            with ui.column().classes(
                                "w-full items-center q-py-md gap-2"
                            ):
                                ui.icon("folder_off", size="2rem").classes("text-grey")
                                ui.label(
                                    f"No repos in {settings.paths.codebases}/"
                                ).classes("text-caption text-center text-grey")
                        else:
                            with ui.scroll_area().classes("w-full").style(
                                "max-height: 40vh"
                            ):
                                for name, cpath in codebases:
                                    already = cpath in existing_ids
                                    with ui.row().classes(
                                        "w-full items-center no-wrap q-pa-xs"
                                    ).style(
                                        "border-bottom: 1px solid var(--clr-border)"
                                    ):
                                        cb = ui.checkbox(
                                            value=already
                                            or cpath in selected_codebases,
                                        ).props(
                                            "dense" + (" disable" if already else "")
                                        )
                                        if not already:

                                            def on_cb(e, _p: str = cpath) -> None:
                                                if e.args:
                                                    selected_codebases.add(_p)
                                                else:
                                                    selected_codebases.discard(_p)
                                                _update_summary()

                                            cb.on("update:model-value", on_cb)

                                        with ui.column().classes("flex-1 gap-0").style(
                                            "min-width: 0"
                                        ):
                                            ui.label(name).classes(
                                                "text-body2 text-ellipsis"
                                            )
                                            ui.label(cpath).classes(
                                                "text-caption text-grey text-ellipsis"
                                            )

                # Summary + add button (shared across tabs)
                summary_label = ui.label("").classes("text-caption text-grey q-mt-sm")
                add_btn = (
                    ui.button("Add to Context", on_click=lambda: None)
                    .props("unelevated no-caps color=secondary disable")
                    .classes("w-full q-mt-sm")
                )

            def _update_summary() -> None:
                na = len(selected_articles)
                nc = len(selected_codebases)
                parts = []
                if na:
                    parts.append(f"{na} article{'s' if na != 1 else ''}")
                if nc:
                    parts.append(f"{nc} codebase{'s' if nc != 1 else ''}")
                if parts:
                    summary_label.set_text(" \u00b7 ".join(parts) + " selected")
                    add_btn.props(remove="disable")
                else:
                    summary_label.set_text("")
                    add_btn.props(add="disable")

            def _render_articles(filter_text: str = "") -> None:
                articles_col.clear()
                ft = filter_text.lower().strip()
                matches = 0
                with articles_col:
                    for a in all_articles:
                        title = a.title or a.url or a.content_id
                        if ft and ft not in title.lower():
                            continue
                        matches += 1
                        already_added = a.content_id in existing_ids
                        cid = a.content_id

                        with ui.row().classes(
                            "w-full items-center no-wrap q-pa-xs"
                        ).style("border-bottom: 1px solid var(--clr-border)"):
                            cb = ui.checkbox(
                                value=already_added or cid in selected_articles,
                            ).props("dense" + (" disable" if already_added else ""))

                            if not already_added:

                                def on_change(e, _cid: str = cid) -> None:
                                    if e.args:
                                        selected_articles.add(_cid)
                                    else:
                                        selected_articles.discard(_cid)
                                    _update_summary()

                                cb.on("update:model-value", on_change)

                            with ui.column().classes("flex-1 gap-0").style(
                                "min-width: 0"
                            ):
                                ui.label(title).classes("text-body2 text-ellipsis")
                                if a.url:
                                    hostname = urlparse(a.url).hostname or ""
                                    ui.label(hostname).classes("text-caption text-grey")

                    if matches == 0:
                        ui.label("No articles match your search").classes(
                            "text-caption text-grey q-pa-md text-center w-full"
                        )

            # Wire search with debounce
            search_timer_ref: list[ui.timer | None] = [None]

            def on_search(e) -> None:
                if search_timer_ref[0]:
                    search_timer_ref[0].deactivate()
                search_timer_ref[0] = ui.timer(
                    0.3,
                    lambda: _render_articles(search_input.value or ""),
                    once=True,
                )

            search_input.on("update:model-value", on_search)

            # Wire add button
            async def do_add() -> None:
                if not selected_articles and not selected_codebases:
                    return
                sid = await self._ensure_session()
                for cid in selected_articles:
                    a = article_map.get(cid)
                    if not a:
                        continue
                    await data.add_research_context(
                        sid,
                        context_type="article",
                        title=a.title or a.url or a.content_id,
                        source_id=a.content_id,
                        url=a.url,
                        content_preview=(a.content_md or "")[:200],
                    )
                for cpath in selected_codebases:
                    name = Path(cpath).name
                    await data.add_research_context(
                        sid,
                        context_type="codebase",
                        title=name,
                        source_id=cpath,
                    )
                dlg.close()
                total = len(selected_articles) + len(selected_codebases)
                ui.notify(
                    f"{total} item{'s' if total != 1 else ''} added",
                    type="positive",
                )
                await self._restore_contexts()

            add_btn.on("click", do_add)

            # Initial render
            _render_articles()

        dlg.open()

    # ── Messages ─────────────────────────────────────────────────────────────

    async def _restore_messages(self) -> None:
        """Restore chat messages from research.db after page reload."""
        if not self._session_id:
            return
        messages = await data.get_research_messages(self._session_id)
        if not messages:
            return
        self._message_container.clear()
        # Use provider from DB session (not current toggle) for correct attribution
        session = await data.get_research_session(self._session_id)
        name = (session.provider if session else self._provider).capitalize()
        for msg in messages:
            bubble = add_chat_message(
                msg.role, msg.content, container=self._message_container, name=name
            )
            # Restore usage label from browser storage
            usage = self._get_usage(msg.id)
            if usage and msg.role in ("claude", "assistant"):
                self._render_usage_label(usage, bubble)
        # Mark all existing contexts as seen (they were sent in earlier turns)
        contexts = await data.get_research_contexts(self._session_id)
        self._seen_context_ids = {c.id for c in contexts}
        # Lock provider toggle — can't switch mid-conversation
        self._lock_provider_toggle()

    # ── Documents ────────────────────────────────────────────────────────────

    async def _render_docs(self) -> None:
        """Render all documents for the current session."""
        if not self._session_id:
            return
        docs = await data.get_research_documents(self._session_id)
        if not docs:
            return
        self._doc_container.clear()
        with self._doc_container:
            ui.label("Documents").classes(
                "text-overline text-weight-bold text-grey q-mt-sm"
            )
            for doc in docs:
                path = Path(doc.file_path)
                try:
                    path.resolve().relative_to(_OUTPUT_DIR.resolve())
                except ValueError:
                    log.warning("research: doc path outside output dir — %s", path)
                    continue
                title = doc.title or path.name
                timestamp = doc.created_at.strftime("%b %d %H:%M")
                header = f"{timestamp} — {title}"
                if path.exists():
                    content = await run.io_bound(path.read_text)
                else:
                    content = doc.content
                self._render_doc_panel(header, content)

    def _render_doc_panel(self, header: str, content: str) -> None:
        """Render a single document as a collapsible expansion panel."""
        with self._doc_container:
            with ui.expansion(header, icon="description", value=False).classes(
                "w-full"
            ).props("dense header-class=text-caption"):
                with ui.card().classes("w-full q-pa-md").props("flat bordered"):
                    ui.markdown(
                        content,
                        extras=MARKDOWN_EXTRAS,
                    ).classes("w-full")

    def _append_doc_panel(self, title: str, content: str) -> None:
        """Append a new document panel without re-rendering all docs."""
        from datetime import datetime, timezone

        timestamp = datetime.now(tz=timezone.utc).strftime("%b %d %H:%M")
        header = f"{timestamp} — {title}"
        # Show "Documents" label if this is the first doc
        if not self._doc_container.default_slot.children:
            with self._doc_container:
                ui.label("Documents").classes(
                    "text-overline text-weight-bold text-grey q-mt-sm"
                )
        self._render_doc_panel(header, content)

    async def _find_new_doc(self) -> Path | None:
        """Check if Claude wrote a new document to the output directory."""
        if not _OUTPUT_DIR.exists() or not self._session_id:
            return None
        session = await data.get_research_session(self._session_id)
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
        existing = await data.get_latest_research_document(self._session_id)
        if existing and existing.file_path == str(latest):
            return None
        return latest

    # ── Session management ───────────────────────────────────────────────────

    async def _new_session(self, *, reset_provider: bool = True) -> None:
        """Start a fresh research session."""
        self._set_session_id(None)
        self._message_container.clear()
        self._doc_container.clear()
        self._context_items_col.clear()
        self._context_empty.set_visibility(True)
        self._token_warning.set_visibility(False)
        self._empty_state.set_visibility(True)
        self._message_container.set_visibility(False)
        self._input.props(add="disable")
        self._send_btn.props(add="disable")
        self._web_btn.props(add="disable")
        if reset_provider:
            # Reset provider to default without triggering on_change
            self._set_provider("gemini")
            self._provider_toggle.value = "gemini"
            self._provider_toggle.update()
        self._unlock_provider_toggle()

    async def _ensure_session(self) -> str:
        """Get or create a research session."""
        if self._session_id:
            session = await data.get_research_session(self._session_id)
            if session:
                return self._session_id

        sid = await data.create_research_session(provider=self._provider)
        self._set_session_id(sid)
        return sid

    async def attach_brief(self, brief) -> None:  # type: ignore[no-untyped-def]
        """Attach a `BriefRow` as a text context in the current session.

        The brief body is written to `data/research_context/brief_<id>.md`
        so the agentic CLI can `Read` it (matches the article-context
        idiom). Called by the Briefs tab's "Open in Research" action —
        keeps the research textarea empty for the user's actual question.
        """
        sid = await self._ensure_session()
        _CONTEXT_DIR.mkdir(parents=True, exist_ok=True)
        path = _CONTEXT_DIR / f"brief_{brief.brief_id}.md"
        path.write_text(
            f"# {brief.title}\n\n> {brief.question}\n\n{brief.body}",
            encoding="utf-8",
        )
        await data.add_research_context(
            sid,
            context_type="text",
            title=f"Brief: {brief.title}",
            source_id=str(path.resolve()),
            content_preview=brief.body[:200],
        )
        await self._restore_contexts()
        ui.notify(f"Brief '{brief.title}' added as context", type="positive")

    # ── Send ─────────────────────────────────────────────────────────────────

    @staticmethod
    def _tool_label(tool_name: str, tool_input: dict) -> str:
        """Convert a tool_use event into a friendly progress label."""
        labels = {
            "Read": lambda i: f"Reading {Path(i.get('file_path', '')).name}...",
            "Glob": lambda i: f"Searching for {i.get('pattern', 'files')}...",
            "Grep": lambda i: f"Searching for \"{i.get('pattern', '')}\"...",
            "Write": lambda i: f"Writing {Path(i.get('file_path', '')).name}...",
            "WebSearch": lambda i: f"Searching web: {i.get('query', '')}...",
            "WebFetch": lambda i: f"Fetching {i.get('url', 'page')}...",
        }
        fn = labels.get(tool_name)
        if fn:
            try:
                return fn(tool_input)
            except Exception:
                pass
        return f"Using {tool_name}..."

    def _toggle_web_research(self) -> None:
        """Toggle web search on/off."""
        self._web_research = not self._web_research
        color = "secondary" if self._web_research else "grey-6"
        tip = "Disable web search" if self._web_research else "Enable web search"
        self._web_btn.props(f"color={color}")
        self._web_btn.tooltip(tip)

    async def _handle_provider_toggle(self, e) -> None:
        """NiceGUI on_change handler for the provider toggle."""
        await self._on_provider_change(e.value)

    async def _on_provider_change(self, provider: str) -> None:
        """Handle provider toggle change — force new session."""
        if provider == self._provider:
            return
        self._set_provider(provider)
        await self._new_session(reset_provider=False)

    def _lock_provider_toggle(self) -> None:
        """Disable the provider toggle after the first message is sent."""
        self._provider_toggle.props(add="disable")
        self._toggle_tooltip.set_text("Start a new session to switch provider")
        self._toggle_tooltip.set_visibility(True)

    def _unlock_provider_toggle(self) -> None:
        """Re-enable the provider toggle (new session)."""
        self._provider_toggle.props(remove="disable")
        self._toggle_tooltip.set_visibility(False)

    async def _cancel_research(self) -> None:
        """Cancel the current research request."""
        self._cancel_requested = True
        if self._current_proc and self._current_proc.returncode is None:
            log.info("research: cancelling pid=%d", self._current_proc.pid)
            self._current_proc.kill()

    # ── Background stream task ──────────────────────────────────────────────

    @staticmethod
    async def _run_background_stream(
        state: StreamState,
        prompt: str,
        resume_session: str | None,
        add_dirs: list[str],
        web_research: bool,
    ) -> None:
        """Run CLI stream in background, populating StreamState.

        Decoupled from UI — writes events to state.events and JSONL file.
        Can complete even if no page is connected.
        """
        jsonl_path = _STREAM_DIR / f"{state.session_id}.jsonl"
        state.jsonl_path = jsonl_path
        assistant_text = ""

        try:
            jsonl_file = jsonl_path.open("a")

            if state.provider == "gemini":
                policy = build_policy_file(web_research=web_research)
                log.info(
                    "research: provider=gemini web=%s policy=%s",
                    web_research,
                    policy,
                )
                stream = run_gemini_streaming(
                    prompt,
                    resume_session=resume_session,
                    system_prompt=build_gemini_system_prompt(),
                    include_dirs=add_dirs or None,
                    policy_file=policy,
                )
            else:
                tools = list(_RESEARCH_TOOLS)
                if web_research:
                    tools.extend(["WebSearch", "WebFetch"])
                log.info(
                    "research: provider=claude web=%s allowed=%s denied=%s",
                    web_research,
                    tools,
                    _RESEARCH_DENIED,
                )
                stream = run_claude_streaming(
                    prompt,
                    resume_session=resume_session,
                    persist_session=True,
                    allowed_tools=tools,
                    denied_tools=_RESEARCH_DENIED,
                    system_prompt=build_system_prompt(),
                    permission_mode=_PERMISSION_MODE,
                    add_dirs=add_dirs or None,
                )

            async for event in stream:
                # Store proc reference
                if "_proc" in event:
                    state.proc = event["_proc"]

                # Strip non-serializable _proc before storing
                stored = {k: v for k, v in event.items() if k != "_proc"}
                stored["_ts"] = time.time()
                state.events.append(stored)

                # Write to JSONL backup
                try:
                    jsonl_file.write(json.dumps(stored) + "\n")
                    jsonl_file.flush()
                except OSError:
                    pass

                ev_type = event.get("type", "")

                # Extract result and usage per provider
                if state.provider == "gemini":
                    if ev_type == "init":
                        state.cli_session = event.get("session_id")
                    elif ev_type == "message":
                        role = event.get("role", "")
                        if role == "assistant":
                            content = event.get("content", "")
                            if content:
                                if event.get("delta"):
                                    assistant_text += content
                                else:
                                    assistant_text = content
                    elif ev_type == "result":
                        state.result = assistant_text or ""
                        stats = event.get("stats", {})
                        state.usage = {
                            "input_tokens": stats.get("input_tokens", 0),
                            "output_tokens": stats.get("output_tokens", 0),
                            "duration_ms": stats.get("duration_ms", 0),
                        }
                else:  # claude
                    if ev_type == "result":
                        state.result = event.get("result", "")
                        state.cli_session = event.get("session_id")
                        usage = event.get("usage", {})
                        in_tok = (
                            usage.get("input_tokens", 0)
                            + usage.get("cache_read_input_tokens", 0)
                            + usage.get("cache_creation_input_tokens", 0)
                        )
                        out_tok = usage.get("output_tokens", 0)
                        state.usage = {
                            "input_tokens": in_tok,
                            "output_tokens": out_tok,
                            "duration_ms": event.get("duration_ms", 0),
                            "cost_usd": event.get("total_cost_usd"),
                        }

            # Fallback for gemini
            if not state.result and assistant_text:
                state.result = assistant_text

            # Write _done sentinel
            done = {"type": "_done", "result": state.result, "_ts": time.time()}
            if state.cli_session:
                done["cli_session"] = state.cli_session
            jsonl_file.write(json.dumps(done) + "\n")
            jsonl_file.flush()

        except asyncio.CancelledError:
            state.error = "Research cancelled."
            raise
        except Exception as exc:
            state.error = f"Error: {type(exc).__name__} — {exc}"
            log.error("research: background stream failed — %s", exc)
        finally:
            try:
                jsonl_file.close()
            except Exception:
                pass

    async def _on_send(self) -> None:
        """Handle user submitting a question. Uses streaming for live progress."""
        if self._processing:
            return
        # Prevent duplicate submission if a background stream is still running
        if self._session_id and self._session_id in _active:
            return

        text = self._input.value.strip()
        if not text:
            return

        # Need context or a resumed session
        has_claude_session = False
        has_db_context = False
        if self._session_id:
            session = await data.get_research_session(self._session_id)
            has_claude_session = bool(session and session.claude_session)
            contexts = await data.get_research_contexts(self._session_id)
            has_db_context = len(contexts) > 0
        if not has_claude_session and not has_db_context:
            return

        text = sanitise_input(text)
        self._input.set_value("")

        sid = await self._ensure_session()

        # Persist user message and lock provider
        await data.add_research_message(sid, "user", text)
        add_chat_message("user", text, container=self._message_container)
        self._lock_provider_toggle()

        # Show loading with cancel button
        self._processing = True
        self._input.props(add="disable")
        self._send_btn.props(add="disable loading")

        provider_name = self._provider.capitalize()
        with self._message_container:
            spinner_msg = ui.chat_message(name=provider_name).classes(
                "chat-msg-streaming"
            )
            with spinner_msg:
                with ui.row().classes("items-center gap-3").props(
                    'role="status" aria-live="polite"'
                ):
                    ui.spinner(size="sm")
                    status_label = ui.label("Starting...")
                    ui.button(icon="close", on_click=self._cancel_research).props(
                        'flat round dense size=xs aria-label="Cancel research"'
                    ).style("color: var(--clr-destructive)").tooltip("Cancel")

        self._scroll_to_bottom()
        spinner_deleted = False

        try:
            # Get contexts and build prompt
            session = await data.get_research_session(sid)
            claude_session = session.claude_session if session else None
            contexts = await data.get_research_contexts(sid)

            if claude_session and not (
                set(c.id for c in contexts) - self._seen_context_ids
            ):
                prompt = text
                add_dirs: list[str] = []
            else:
                prompt, add_dirs, new_seen = await run.io_bound(
                    build_prompt,
                    text,
                    contexts,
                    self._seen_context_ids,
                    _CONTEXT_DIR,
                    session_id=sid,
                    claude_session=claude_session,
                )
                self._seen_context_ids.update(new_seen)

            # Launch background stream task — decoupled from UI so it
            # survives page refresh. UI polls state for updates.
            self._cancel_requested = False

            # Create a placeholder proc (will be replaced by the real one)
            state = StreamState(
                proc=None,  # type: ignore[arg-type]
                provider=self._provider,
                session_id=sid,
            )
            _active[sid] = state

            bg_task = asyncio.create_task(
                self._run_background_stream(
                    state, prompt, claude_session, add_dirs, self._web_research
                )
            )

            # Poll state for UI updates until stream completes.
            # If the client disconnects (page refresh), exit cleanly —
            # the background task continues and _active keeps state for reconnect.
            seen_count = 0
            client_alive = True
            while not bg_task.done():
                # Update proc reference for cancel
                if state.proc is not None:
                    self._current_proc = state.proc

                # Process new events for UI status
                try:
                    while seen_count < len(state.events):
                        event = state.events[seen_count]
                        seen_count += 1
                        ev_type = event.get("type", "")
                        if self._provider == "claude" and ev_type == "assistant":
                            msg = event.get("message", {})
                            for block in msg.get("content", []):
                                if block.get("type") == "tool_use":
                                    status_label.set_text(
                                        self._tool_label(
                                            block.get("name", ""),
                                            block.get("input", {}),
                                        )
                                    )
                                elif block.get("type") == "text":
                                    status_label.set_text("Generating response...")
                        elif self._provider == "gemini":
                            if ev_type == "tool_use":
                                status_label.set_text(
                                    self._tool_label(
                                        event.get("tool_name", ""),
                                        event.get("parameters", {}),
                                    )
                                )
                            elif (
                                ev_type == "message"
                                and event.get("role") == "assistant"
                            ):
                                status_label.set_text("Generating response...")
                except Exception:
                    # Client disconnected — UI elements deleted.
                    # Exit poll loop; background task continues for reconnect.
                    log.info(
                        "research: client disconnected, stream continues in background"
                    )
                    client_alive = False
                    return

                # Check cancel
                if self._cancel_requested:
                    bg_task.cancel()
                    try:
                        await bg_task
                    except asyncio.CancelledError:
                        pass
                    break

                await asyncio.sleep(0.1)

            # Handle cancel
            if self._cancel_requested:
                spinner_deleted = True
                spinner_msg.delete()
                add_chat_message(
                    "error",
                    "Research cancelled.",
                    container=self._message_container,
                    name=provider_name,
                )
                await data.add_research_message(sid, "error", "Research cancelled.")
                _active.pop(sid, None)
                return

            # Handle error
            if state.error:
                raise RuntimeError(state.error)

            result = state.result or ""

            # Handle stale session — retry fresh
            if not result and claude_session:
                log.warning(
                    "research: possible stale session %s, retrying fresh",
                    claude_session,
                )
                await data.update_research_session(sid, claude_session=None)
                self._seen_context_ids.clear()
                prompt, add_dirs, new_seen = await run.io_bound(
                    build_prompt,
                    text,
                    contexts,
                    self._seen_context_ids,
                    _CONTEXT_DIR,
                    session_id=sid,
                )
                self._seen_context_ids.update(new_seen)
                status_label.set_text("Retrying...")

                state2 = StreamState(
                    proc=None,  # type: ignore[arg-type]
                    provider=self._provider,
                    session_id=sid,
                )
                _active[sid] = state2
                bg_task2 = asyncio.create_task(
                    self._run_background_stream(
                        state2, prompt, None, add_dirs, self._web_research
                    )
                )
                await bg_task2
                if state2.error:
                    raise RuntimeError(state2.error)
                result = state2.result or ""
                state = state2

            if not result:
                raise RuntimeError(f"{provider_name} returned no result")

            # ── DB writes first (always complete, no UI dependency) ───────
            if state.cli_session:
                await data.update_research_session(
                    sid, claude_session=state.cli_session
                )

            document_id = None
            doc_title = None
            doc_content = None
            new_doc = await self._find_new_doc()
            if new_doc:
                try:
                    doc_content = new_doc.read_text()
                except FileNotFoundError:
                    log.warning("research: doc disappeared — %s", new_doc)
                else:
                    for line in doc_content.splitlines():
                        if line.startswith("# "):
                            doc_title = line[2:].strip()
                            break
                    document_id = await data.add_research_document(
                        sid, str(new_doc), doc_content, title=doc_title
                    )
                    log.info("research: document written — %s", new_doc)

            msg_id = await data.add_research_message(
                sid, "assistant", result, document_id=document_id
            )
            if state.usage:
                self._save_usage(msg_id, state.usage)

            # Clean up stream state and file
            _active.pop(sid, None)
            if state.jsonl_path and state.jsonl_path.exists():
                try:
                    state.jsonl_path.unlink()
                except OSError:
                    pass

            # ── UI rendering (skip if client disconnected) ────────────────
            if not self._message_container.is_deleted:
                try:
                    spinner_deleted = True
                    spinner_msg.delete()
                    if doc_content is not None and new_doc is not None:
                        self._append_doc_panel(doc_title or new_doc.name, doc_content)
                    bubble = add_chat_message(
                        "claude",
                        result,
                        container=self._message_container,
                        name=provider_name,
                    )
                    if state.usage:
                        self._render_usage_label(state.usage, bubble)
                except RuntimeError:
                    pass  # Client torn down

        except Exception as exc:
            log.error("research: %s CLI failed — %s", provider_name, exc)
            # Persist error to DB (always succeeds)
            error_type = type(exc).__name__
            error_text = f"Error: {error_type} — {exc}"
            try:
                await data.add_research_message(sid, "error", error_text)
            except Exception:
                log.warning("research: failed to persist error message")
            # Render error in UI (skip if client disconnected)
            if not self._message_container.is_deleted:
                try:
                    if not spinner_deleted:
                        spinner_deleted = True
                        spinner_msg.delete()
                    add_chat_message(
                        "error",
                        error_text,
                        container=self._message_container,
                        name=provider_name,
                    )
                except RuntimeError:
                    pass

        finally:
            # Don't remove from _active if client disconnected — reconnect needs it
            if client_alive:
                _active.pop(sid, None)
            self._processing = False
            self._current_proc = None
            self._cancel_requested = False
            if not self._send_btn.is_deleted:
                try:
                    self._send_btn.props(remove="loading")
                    if has_db_context or has_claude_session:
                        self._input.props(remove="disable")
                        self._send_btn.props(remove="disable")
                        self._input.run_method("focus")
                    self._scroll_to_bottom()
                except RuntimeError:
                    pass  # Client disconnected

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _render_usage_label(self, usage: dict, bubble_wrapper: ui.element) -> None:
        """Render a compact usage stats line directly inside *bubble_wrapper*.

        Placing the label inside the same wrapper div as the chat bubble means
        it inherits the bubble's left alignment automatically — no pixel offsets
        needed.
        """
        parts: list[str] = []
        in_tok = usage.get("input_tokens", 0)
        out_tok = usage.get("output_tokens", 0)
        if in_tok or out_tok:
            parts.append(f"{in_tok + out_tok:,} tok ({in_tok:,} in / {out_tok:,} out)")
        duration = usage.get("duration_ms", 0)
        if duration:
            secs = duration / 1000
            parts.append(f"{secs:.1f}s")
        cost = usage.get("cost_usd")
        if cost:
            parts.append(f"${cost:.4f}")
        if parts:
            with bubble_wrapper:
                ui.label(" · ".join(parts)).classes("usage-stats")

    async def load_session(self, research_session_id: str) -> None:
        """Load a past research session by ID. Called from the sidebar."""
        session = await data.get_research_session(research_session_id)
        if not session:
            log.warning("research: session %s not found", research_session_id)
            return

        self._set_session_id(research_session_id)

        # Clear previous session UI, then restore from DB
        self._message_container.clear()
        self._doc_container.clear()
        await self._restore_contexts()
        await self._restore_messages()
        await self._render_docs()
        await self._update_input_state()

    def _scroll_to_bottom(self) -> None:
        """Scroll the message container to show the latest message."""
        scroll_to_bottom(str(self._message_container.id))


def build_research_panel() -> ResearchPanel:
    """Build and return the research panel. Called from page.py."""
    return ResearchPanel().build()
