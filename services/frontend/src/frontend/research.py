# src/frontend/research.py
# Research panel — text chat with Claude Code CLI.
#
# Users select context via a picker dialog:
#   - Articles from raw_store.db (written to files for Claude to Read)
#   - Codebases from data/codebases/ (passed as --add-dir flags)
# Claude has Read/Glob/Grep access to the working directory + added dirs,
# and Write access to data/research_output/ for analysis documents.
# Sessions, messages, contexts, and documents persist in research.db.

import asyncio
import logging

from pathlib import Path
from urllib.parse import urlparse

from core.claude_cli import run_claude_streaming, sanitise_input
from knowledge import research_store, store
from nicegui import app, run, ui

from .theme import theme

log = logging.getLogger(__name__)

# Directory where Claude writes research output documents.
_OUTPUT_DIR = Path("data/research_output")

# Directory where article context files are written for Claude to Read.
_CONTEXT_DIR = Path("data/research_context")

# Browser storage key — only stores pointer to active DB session.
_STORAGE_KEY = "research_panel"

# Tools granted to Claude for research — read codebase + write new files.
_RESEARCH_TOOLS = ["Read", "Glob", "Grep", "Write"]
_RESEARCH_DENIED = ["Bash", "Edit"]
_PERMISSION_MODE = "acceptEdits"

# System prompt appended to instruct Claude on context and output format.
# The working directory (/app in Docker) is only the frontend package —
# full project source lives in data/codebases/ via --add-dir.
_SYSTEM_PROMPT = (
    "IMPORTANT: The working directory may only contain a partial runtime snapshot. "
    "If codebases were added as context, read their CLAUDE.md first to understand "
    "the full project structure before answering questions about the codebase. "
    "Do not assume the working directory represents the complete project.\n\n"
    "When the user asks for analysis, planning, or implementation details, "
    "write your response as a markdown file to data/research_output/ with a "
    "descriptive filename (e.g. data/research_output/2026-04-11_llm-wiki-improvements.md). "
    "Then give a brief 2-3 sentence summary of what you wrote. "
    "For short answers or follow-up questions, respond directly without writing a file."
)

# Token warning threshold — warn when total context exceeds this many chars.
# ~200K chars ≈ 50K tokens. No hard cap — user decides.
_TOKEN_WARN_CHARS = 200_000

# Max articles to load in picker dialog
_PICKER_ARTICLE_LIMIT = 50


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
        self._seen_context_ids: set[int] = set()
        self._current_proc: asyncio.subprocess.Process | None = None
        self._cancel_requested = False
        # UI elements — assigned in build(), never None after construction
        self._input: ui.textarea
        self._send_btn: ui.button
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

    def _set_session_id(self, research_session_id: str | None) -> None:
        """Store the active research session ID in browser storage."""
        app.storage.user[_STORAGE_KEY] = {
            "research_session_id": research_session_id,
        }
        self._session_id = research_session_id
        self._seen_context_ids.clear()

    def build(self) -> "ResearchPanel":
        """Build the research panel UI."""
        _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        _CONTEXT_DIR.mkdir(parents=True, exist_ok=True)

        with ui.column().classes("w-full q-px-md q-pb-md q-pt-sm gap-3"):
            # ── Panel title row ───────────────────────────────────────
            with ui.row().classes("w-full items-center q-pb-xs"):
                ui.label("Research").classes("text-overline text-weight-bold text-grey")
                ui.space()
                ui.button(icon="add_circle_outline", on_click=self._new_session).props(
                    f"flat round dense size=sm color={theme.component('btn_fetch')}"
                ).tooltip("New session")

            # ── Single card: context zone + chat ─────────────────────
            with ui.card().classes("w-full content-card q-pa-none"):
                # Context zone — inset header inside the card
                self._context_container = ui.column().classes("w-full gap-1 q-pa-sm")
                with self._context_container:
                    with ui.row().classes("w-full items-center"):
                        ui.icon("attach_file", size="xs").style(
                            "color: var(--clr-muted-foreground, grey)"
                        )
                        ui.label("Context").classes(
                            "text-overline text-weight-bold text-grey q-ml-xs"
                        )
                        ui.space()
                        ui.button(
                            "Add context",
                            icon="add",
                            on_click=self._open_picker,
                        ).props("flat dense size=sm no-caps color=secondary")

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
                            "text-caption text-center"
                        ).style("color: var(--clr-muted-foreground, grey)")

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
                            "text-body2 text-center"
                        ).style("color: var(--clr-muted-foreground, grey)")

                    # Message area (chat bubbles) — scrollable
                    self._message_container = (
                        ui.column()
                        .classes("w-full gap-3 q-pa-xs")
                        .style("overflow-y: auto; overflow-x: hidden; max-height: 60vh")
                    )

                    # Input area
                    with ui.row().classes("w-full items-end gap-2"):
                        self._input = (
                            ui.textarea(placeholder="Ask about your context...")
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

        return self

    # ── Initialisation ───────────────────────────────────────────────────────

    async def _init_async(self) -> None:
        """Async initialisation — loads contexts, messages, and docs from DB."""
        await self._restore_contexts()
        await self._restore_messages()
        await self._render_docs()
        await self._update_input_state()

    # ── Context management ───────────────────────────────────────────────────

    async def _restore_contexts(self) -> None:
        """Restore context cards from DB after page reload."""
        if not self._session_id:
            return
        contexts = await run.io_bound(research_store.get_contexts, self._session_id)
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
            ui.label(ctx.title).classes("text-body2 flex-1").style(
                "overflow: hidden; text-overflow: ellipsis;"
                " white-space: nowrap; min-width: 0"
            )
            if ctx.context_type == "article" and ctx.url:
                hostname = urlparse(ctx.url).hostname or ""
                ui.label(hostname).classes("text-caption text-grey").style(
                    "max-width: 100px; overflow: hidden; text-overflow: ellipsis;"
                    " white-space: nowrap"
                )

            async def remove(ctx_id: int = ctx.id) -> None:
                await run.io_bound(research_store.remove_context, ctx_id)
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
        contexts = await run.io_bound(research_store.get_contexts, self._session_id)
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
                contexts = await run.io_bound(
                    research_store.get_contexts, self._session_id
                )
            has_context = len(contexts or []) > 0
            if not has_context:
                session = await run.io_bound(
                    research_store.get_session, self._session_id
                )
                has_context = bool(session and session.claude_session)
        if has_context:
            self._empty_state.set_visibility(False)
            self._message_container.set_visibility(True)
            self._input.props(remove="disable")
            self._send_btn.props(remove="disable")
        else:
            self._empty_state.set_visibility(True)
            self._message_container.set_visibility(False)
            self._input.props(add="disable")
            self._send_btn.props(add="disable")

    # ── Context picker dialog ────────────────────────────────────────────────

    async def _open_picker(
        self,
    ) -> None:  # noqa: C901 — dialog builder is inherently complex
        """Open the context picker dialog with Articles and Codebases tabs."""
        from core.config import settings

        # Load articles
        try:
            all_articles = await run.io_bound(
                store.get_contents, scrape_status="full", limit=_PICKER_ARTICLE_LIMIT
            )
            all_articles = [a for a in all_articles if a.content_md]
        except Exception:
            log.debug("research: failed to load articles for picker", exc_info=True)
            all_articles = []

        # Load codebases
        codebases_dir = Path(settings.codebases_dir)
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
            msgs = await run.io_bound(research_store.get_messages, self._session_id)
            has_messages = len(msgs) > 0

        # Get already-added context source_ids
        existing_ids: set[str] = set()
        if self._session_id:
            existing = await run.io_bound(research_store.get_contexts, self._session_id)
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
                                ui.icon("lock", size="2rem").style(
                                    "color: var(--clr-muted-foreground, grey)"
                                )
                                ui.label(
                                    "Codebases can only be added before "
                                    "the first message."
                                ).classes("text-caption text-center").style(
                                    "color: var(--clr-muted-foreground, grey)"
                                )
                                ui.label(
                                    "Start a new session to add codebases."
                                ).classes("text-caption text-center").style(
                                    "color: var(--clr-muted-foreground, grey)"
                                )
                        elif not codebases:
                            with ui.column().classes(
                                "w-full items-center q-py-md gap-2"
                            ):
                                ui.icon("folder_off", size="2rem").style(
                                    "color: var(--clr-muted-foreground, grey)"
                                )
                                ui.label(
                                    f"No repos in {settings.codebases_dir}/"
                                ).classes("text-caption text-center").style(
                                    "color: var(--clr-muted-foreground, grey)"
                                )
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
                                            ui.label(name).classes("text-body2").style(
                                                "overflow: hidden; text-overflow: ellipsis;"
                                                " white-space: nowrap"
                                            )
                                            ui.label(cpath).classes(
                                                "text-caption text-grey"
                                            ).style(
                                                "overflow: hidden; text-overflow: ellipsis;"
                                                " white-space: nowrap"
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
                                ui.label(title).classes("text-body2").style(
                                    "overflow: hidden; text-overflow: ellipsis;"
                                    " white-space: nowrap"
                                )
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
                    await run.io_bound(
                        research_store.add_context,
                        sid,
                        context_type="article",
                        title=a.title or a.url or a.content_id,
                        source_id=a.content_id,
                        url=a.url,
                        content_preview=(a.content_md or "")[:200],
                    )
                for cpath in selected_codebases:
                    name = Path(cpath).name
                    await run.io_bound(
                        research_store.add_context,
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

    # ── Prompt building ──────────────────────────────────────────────────────

    async def _build_prompt(
        self, user_text: str, contexts: list[research_store.ContextRow]
    ) -> tuple[str, list[str]]:
        """Build the prompt from all contexts. Returns (prompt_text, add_dirs).

        Articles are written to files for Claude to Read (keeps prompt small).
        Codebases become --add-dir flags.
        """
        add_dirs: list[str] = []
        read_instructions: list[str] = []
        codebase_names: list[str] = []

        for ctx in contexts:
            if ctx.id in self._seen_context_ids:
                continue  # Already sent to Claude in a previous turn

            if ctx.context_type == "article":
                path = await self._write_context_file(ctx)
                if path:
                    read_instructions.append(f"Read {path} ({ctx.title})")
            elif ctx.context_type == "codebase" and ctx.source_id:
                add_dirs.append(ctx.source_id)
                codebase_names.append(ctx.title)

            self._seen_context_ids.add(ctx.id)

        parts: list[str] = []
        if read_instructions:
            parts.append(
                "First, read these context files:\n"
                + "\n".join(f"- {r}" for r in read_instructions)
            )
        if codebase_names:
            parts.append(
                "You have access to the following codebases. "
                "Read each codebase's CLAUDE.md first for project structure, "
                "then use Glob/Read/Grep to explore:\n"
                + "\n".join(f"- {name}" for name in codebase_names)
            )
        parts.append(f"---\nQuestion: {user_text}")

        return "\n\n".join(parts), add_dirs

    async def _write_context_file(self, ctx: research_store.ContextRow) -> str | None:
        """Write article content to a file for Claude to Read."""
        if not ctx.source_id:
            return None
        try:
            article = await run.io_bound(store.get_content_by_id, ctx.source_id)
        except Exception:
            log.debug("research: could not load article %s", ctx.source_id)
            return None
        if not article or not article.content_md:
            return None

        filename = f"{self._session_id}_{ctx.id}.md"
        path = _CONTEXT_DIR / filename
        content = (
            f"# {article.title or ctx.title}\n"
            f"{article.url or ''}\n\n"
            f"{article.content_md}"
        )
        await run.io_bound(path.write_text, content)
        return str(path)

    # ── Messages ─────────────────────────────────────────────────────────────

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
        # Mark all existing contexts as seen (they were sent in earlier turns)
        contexts = await run.io_bound(research_store.get_contexts, self._session_id)
        self._seen_context_ids = {c.id for c in contexts}

    # ── Documents ────────────────────────────────────────────────────────────

    async def _render_docs(self) -> None:
        """Render all documents for the current session."""
        if not self._session_id:
            return
        docs = await run.io_bound(research_store.get_documents, self._session_id)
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
                    ui.markdown(content, extras=["fenced-code-blocks"]).classes(
                        "w-full"
                    )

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
        existing = await run.io_bound(
            research_store.get_latest_document, self._session_id
        )
        if existing and existing.file_path == str(latest):
            return None
        return latest

    # ── Session management ───────────────────────────────────────────────────

    async def _new_session(self) -> None:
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

    async def _ensure_session(self) -> str:
        """Get or create a research session."""
        if self._session_id:
            session = await run.io_bound(research_store.get_session, self._session_id)
            if session:
                return self._session_id

        sid = await run.io_bound(research_store.create_session)
        self._set_session_id(sid)
        return sid

    # ── Send ─────────────────────────────────────────────────────────────────

    @staticmethod
    def _tool_label(tool_name: str, tool_input: dict) -> str:
        """Convert a tool_use event into a friendly progress label."""
        labels = {
            "Read": lambda i: f"Reading {Path(i.get('file_path', '')).name}...",
            "Glob": lambda i: f"Searching for {i.get('pattern', 'files')}...",
            "Grep": lambda i: f"Searching for \"{i.get('pattern', '')}\"...",
            "Write": lambda i: f"Writing {Path(i.get('file_path', '')).name}...",
        }
        fn = labels.get(tool_name)
        if fn:
            try:
                return fn(tool_input)
            except Exception:
                pass
        return f"Using {tool_name}..."

    async def _cancel_research(self) -> None:
        """Cancel the current research request."""
        self._cancel_requested = True
        if self._current_proc and self._current_proc.returncode is None:
            log.info("research: cancelling pid=%d", self._current_proc.pid)
            self._current_proc.kill()

    async def _on_send(self) -> None:
        """Handle user submitting a question. Uses streaming for live progress."""
        if self._processing:
            return

        text = self._input.value.strip()
        if not text:
            return

        # Need context or a resumed session
        has_claude_session = False
        has_db_context = False
        if self._session_id:
            session = await run.io_bound(research_store.get_session, self._session_id)
            has_claude_session = bool(session and session.claude_session)
            contexts = await run.io_bound(research_store.get_contexts, self._session_id)
            has_db_context = len(contexts) > 0
        if not has_claude_session and not has_db_context:
            return

        text = sanitise_input(text)
        self._input.set_value("")

        sid = await self._ensure_session()

        # Persist user message
        await run.io_bound(research_store.add_message, sid, "user", text)
        with self._message_container:
            ui.chat_message(text=text, name="You", sent=True).classes("chat-msg-user")

        # Show loading with cancel button
        self._processing = True
        self._input.props(add="disable")
        self._send_btn.props(add="disable loading")

        with self._message_container:
            spinner_msg = ui.chat_message(name="Claude").classes("chat-msg-streaming")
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
            session = await run.io_bound(research_store.get_session, sid)
            claude_session = session.claude_session if session else None
            contexts = await run.io_bound(research_store.get_contexts, sid)

            if claude_session and not (
                set(c.id for c in contexts) - self._seen_context_ids
            ):
                prompt = text
                add_dirs: list[str] = []
            else:
                prompt, add_dirs = await self._build_prompt(text, contexts)

            # Stream events from Claude.
            # NOTE: _run_stream must be awaited in the same task as _on_send
            # because it mutates status_label which requires the active
            # NiceGUI client context.
            self._cancel_requested = False
            result = ""
            new_claude_session = None

            async def _run_stream(
                p: str,
                resume: str | None,
                dirs: list[str],
            ) -> tuple[str, str | None]:
                """Run streaming, return (result, session_id). Checks cancel flag."""
                _result = ""
                _session_id = None
                async for event in run_claude_streaming(
                    p,
                    resume_session=resume,
                    persist_session=True,
                    allowed_tools=_RESEARCH_TOOLS,
                    denied_tools=_RESEARCH_DENIED,
                    system_prompt=_SYSTEM_PROMPT,
                    permission_mode=_PERMISSION_MODE,
                    add_dirs=dirs or None,
                ):
                    ev_type = event.get("type", "")

                    # Store proc reference for cancel
                    if "_proc" in event:
                        self._current_proc = event["_proc"]

                    # Check cancel flag after each event
                    if self._cancel_requested:
                        break

                    if ev_type == "assistant":
                        msg = event.get("message", {})
                        for block in msg.get("content", []):
                            if block.get("type") == "tool_use":
                                label = self._tool_label(
                                    block.get("name", ""),
                                    block.get("input", {}),
                                )
                                status_label.set_text(label)
                            elif block.get("type") == "text":
                                status_label.set_text("Generating response...")

                    elif ev_type == "result":
                        _result = event.get("result", "")
                        _session_id = event.get("session_id")

                return _result, _session_id

            result, new_claude_session = await _run_stream(
                prompt, claude_session, add_dirs
            )

            # Check cancel
            if self._cancel_requested:
                spinner_deleted = True
                spinner_msg.delete()
                with self._message_container:
                    ui.chat_message(text="Research cancelled.", name="Claude").classes(
                        "chat-msg-error"
                    )
                await run.io_bound(
                    research_store.add_message, sid, "error", "Research cancelled."
                )
                return

            # Handle stale session — retry fresh
            if not result and claude_session:
                if self._current_proc and self._current_proc.returncode != 0:
                    log.warning(
                        "research: possible stale session %s, retrying fresh",
                        claude_session,
                    )
                    await run.io_bound(
                        research_store.update_session, sid, claude_session=None
                    )
                    self._seen_context_ids.clear()
                    prompt, add_dirs = await self._build_prompt(text, contexts)
                    status_label.set_text("Retrying...")
                    result, new_claude_session = await _run_stream(
                        prompt, None, add_dirs
                    )
                    if self._cancel_requested:
                        spinner_deleted = True
                        spinner_msg.delete()
                        with self._message_container:
                            ui.chat_message(
                                text="Research cancelled.", name="Claude"
                            ).classes("chat-msg-error")
                        await run.io_bound(
                            research_store.add_message,
                            sid,
                            "error",
                            "Research cancelled.",
                        )
                        return

            # Guard against blank result (crash, no result event)
            if not result:
                raise RuntimeError("Claude returned no result")

            if new_claude_session:
                await run.io_bound(
                    research_store.update_session,
                    sid,
                    claude_session=new_claude_session,
                )

            # Remove spinner (set flag first to avoid masking exceptions)
            spinner_deleted = True
            spinner_msg.delete()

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
                    self._append_doc_panel(title or new_doc.name, content)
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

        except Exception as exc:
            if not spinner_deleted:
                spinner_deleted = True
                spinner_msg.delete()
            log.error("research: Claude CLI failed — %s", exc)
            error_type = type(exc).__name__
            error_text = f"Error: {error_type} — {exc}"
            await run.io_bound(research_store.add_message, sid, "error", error_text)
            with self._message_container:
                ui.chat_message(text=error_text, name="Claude").classes(
                    "chat-msg-error"
                )

        finally:
            self._processing = False
            self._current_proc = None
            self._cancel_requested = False
            self._send_btn.props(remove="loading")
            if has_db_context or has_claude_session:
                self._input.props(remove="disable")
                self._send_btn.props(remove="disable")
                self._input.run_method("focus")
            self._scroll_to_bottom()

    # ── Helpers ──────────────────────────────────────────────────────────────

    async def load_session(self, research_session_id: str) -> None:
        """Load a past research session by ID. Called from the sidebar."""
        session = await run.io_bound(research_store.get_session, research_session_id)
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
        """Scroll the message container to show the latest message.

        Uses document.getElementById (not NiceGUI's getElement which returns
        a Vue component without $el). requestAnimationFrame defers the scroll
        until after Vue has flushed the new DOM nodes.
        """
        ui.run_javascript(
            "requestAnimationFrame(() => {"
            f"  const el = document.getElementById('{self._message_container.id}');"
            "  if (el) el.scrollTop = el.scrollHeight;"
            "});"
        )


def build_research_panel() -> ResearchPanel:
    """Build and return the research panel. Called from page.py."""
    return ResearchPanel().build()
