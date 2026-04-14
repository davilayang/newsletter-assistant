# src/frontend/page.py
# NiceGUI page layout, refresh callbacks, and timers.

import json
import logging
import math

from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from core.notes import NOTES_DIR
from knowledge import session_store, store, vector_store
from nicegui import app, events, run, ui

from .livekit_widget import _AUDIO_WIDGET_HTML, _AUDIO_WIDGET_JS
from .theme import theme

log = logging.getLogger(__name__)

_CONFIG_DIR = Path(__file__).parents[4] / "config"
_QUICK_REPLIES_PATH = _CONFIG_DIR / "quick_replies.yaml"
_NEWSLETTERS_PATH = _CONFIG_DIR / "newsletters.yaml"


def _format_ts(dt: datetime, fmt: str, tz: str | None = None) -> str:
    """Format a datetime with optional timezone conversion.

    If *tz* is a valid IANA timezone name, *dt* is converted from UTC first.
    Falls back to formatting as-is if the timezone is unknown.
    """
    if tz:
        try:
            dt = dt.astimezone(ZoneInfo(tz))
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return dt.strftime(fmt)


def _get_browser_tz() -> str | None:
    """Return browser timezone from tab storage, or None.

    Returns None before the client connection is established (initial render)
    and before the tz_ready JS event fires. Timestamps fall back to UTC.
    """
    try:
        return app.storage.tab.get("tz")
    except RuntimeError:
        return None


def _load_quick_replies() -> list[dict[str, str]]:
    """Load quick reply chip presets from quick_replies.yaml."""
    with _QUICK_REPLIES_PATH.open() as f:
        return yaml.safe_load(f)


def _load_newsletter_chips() -> list[dict[str, str]]:
    """Derive newsletter shortcut chip data from newsletters.yaml."""
    with _NEWSLETTERS_PATH.open() as f:
        registry: dict = yaml.safe_load(f)
    chips: list[dict[str, str]] = []
    for key, entry in registry.items():
        chip_label = entry.get("chip_label") or entry["speech_aliases"][0]
        logo = ""
        if domain := entry.get("favicon_domain"):
            logo = f"https://www.google.com/s2/favicons?domain={domain}&sz=64"
        chips.append(
            {
                "key": key,
                "label": chip_label,
                "message": f"Fetch latest {chip_label} newsletter [newsletter={key}]",
                "title": entry["label"],
                "logo": logo,
            }
        )
    return chips


_QUICK_REPLIES: list[dict[str, str]] = _load_quick_replies()
_NEWSLETTER_CHIPS: list[dict[str, str]] = _load_newsletter_chips()

_CSS_PATH = Path(__file__).parent / "styles.css"
_CSS = _CSS_PATH.read_text()

_SESSIONS_PER_PAGE = 5
_SESSIONS_MAX = 25
_RESEARCH_PER_PAGE = 5
_RESEARCH_MAX = 20


# ── Component builders ────────────────────────────────────────────────────────


def _build_header() -> ui.left_drawer:
    """Build header bar and left drawer shell. Returns drawer."""
    dark = ui.dark_mode(None)
    # Cycle: Auto → Dark → Light → Auto
    _DARK_CYCLE: list[bool | None] = [None, True, False]
    _DARK_ICONS: dict[bool | None, str] = {
        None: "brightness_auto",
        True: "dark_mode",
        False: "light_mode",
    }
    _DARK_LABELS: dict[bool | None, str] = {
        None: "Auto (system)",
        True: "Dark mode",
        False: "Light mode",
    }

    with ui.header().classes("items-center gap-2 no-wrap").style(
        "min-height:48px; height:48px"
    ):
        drawer_toggle_btn = (
            ui.button(icon="menu").props("flat round dense").classes("flex-none")
        )
        ui.element("div").classes("flex-1")
        ui.label("Glean").style(
            "font-family:'Space Grotesk',sans-serif; font-weight:500;"
            " font-size:1.15rem; letter-spacing:0.06em; color:var(--clr-secondary)"
        )
        ui.element("div").classes("flex-1")

        def _cycle_dark() -> None:
            idx = _DARK_CYCLE.index(dark.value)
            nxt = _DARK_CYCLE[(idx + 1) % len(_DARK_CYCLE)]
            dark.set_value(nxt)
            theme_btn.props(f"icon={_DARK_ICONS[nxt]}")
            theme_tip.text = _DARK_LABELS[nxt]

        theme_btn = (
            ui.button(icon="brightness_auto", on_click=_cycle_dark)
            .props("flat round dense")
            .classes("flex-none")
        )
        with theme_btn:
            theme_tip = ui.tooltip("Auto (system)")

    drawer = (
        ui.left_drawer(top_corner=True, bottom_corner=True)
        .props("breakpoint=768 width=380 bordered")
        .classes("q-pa-md")
        .style("overflow-y: auto")
    )
    drawer_toggle_btn.on("click", lambda: drawer.toggle())
    return drawer


def _build_drawer_contents(
    drawer: ui.left_drawer,
) -> tuple[ui.label, ui.column, ui.input, ui.button, ui.column, ui.column, ui.column]:
    """Build the drawer contents: article list, search, sessions, researches, and preferences. Returns refs."""
    with drawer:
        content_header = ui.label("0 today · 0 total").classes(
            "text-subtitle1 text-weight-bold q-mb-sm"
        )
        content_container = ui.column().classes("w-full gap-1")

        ui.separator().classes("q-my-lg").classes("separator-subtle")
        ui.label("Search").classes("text-overline text-weight-bold text-grey q-mb-xs")
        with ui.column().classes("w-full gap-2"):
            search_input = (
                ui.input(placeholder="Search articles…")
                .classes("w-full")
                .props("outlined dense clearable")
            )
            search_btn = (
                ui.button("Search", icon="search")
                .props('unelevated type="button"')
                .classes("w-full")
            )

        ui.separator().classes("q-my-lg").classes("separator-subtle")
        ui.label("Past Sessions").classes(
            "text-overline text-weight-bold text-grey q-mb-xs"
        )
        sessions_container = ui.column().classes("w-full gap-1")

        ui.separator().classes("q-my-lg").classes("separator-subtle")
        ui.label("Research History").classes(
            "text-overline text-weight-bold text-grey q-mb-xs"
        )
        research_sessions_container = ui.column().classes("w-full gap-1")

        ui.separator().classes("q-my-lg").classes("separator-subtle")
        ui.label("Preferences").classes(
            "text-overline text-weight-bold text-grey q-mb-xs"
        )
        preferences_container = ui.column().classes("w-full gap-1")

    return (
        content_header,
        content_container,
        search_input,
        search_btn,
        sessions_container,
        research_sessions_container,
        preferences_container,
    )


def _build_main_content() -> (
    tuple[
        ui.column,
        ui.input,
        ui.button,
        ui.row,
        ui.expansion,
        ui.select,
        ui.markdown,
        list[ui.button],
        ui.dropdown_button,
    ]
):
    """Build main content area: voice session, transcript, chat input, notes."""
    with ui.column().classes("w-full q-px-md q-pb-md q-pt-sm gap-4"):
        # Voice session card — title and status are inside the HTML widget
        with ui.card().classes("w-full content-card"):
            # sanitize=False is safe here: _AUDIO_WIDGET_HTML is a static constant
            # with no user-interpolated data. Do NOT pass dynamic content.
            ui.html(_AUDIO_WIDGET_HTML, sanitize=False)

            # Newsletter shortcut chips — dropdown below Connect/Disconnect.
            # Enabled only when connected (same pattern as quick reply chips).
            newsletter_chip_btns: list[ui.button] = []
            newsletter_dropdown = (
                ui.dropdown_button(
                    "Newsletters",
                    icon="rss_feed",
                    auto_close=True,
                    color="secondary",
                )
                .props("outline rounded dense size=xs disable no-caps")
                .classes("newsletter-dropdown q-mt-xs")
            )
            with newsletter_dropdown:
                with ui.row().classes("q-pa-xs gap-1 flex-wrap").style(
                    "max-width: min(340px, 80vw)"
                ):
                    for nl in _NEWSLETTER_CHIPS:
                        icon_prop = f'img:{nl["logo"]}' if nl.get("logo") else "article"
                        btn = (
                            ui.button(nl["label"])
                            .props(
                                f"unelevated rounded dense size=xs"
                                f" color={theme.component('chip_fill')}"
                                f' icon="{icon_prop}"'
                            )
                            .classes("newsletter-chip")
                        )
                        newsletter_chip_btns.append(btn)

        # Streaming caption bar — JS writes directly via lkSetCaption().
        # Collapses to zero height when empty; Python never calls .set_text().
        ui.label("").props("id=lk-caption aria-live=polite")

        # Transcript card
        with ui.card().classes("w-full content-card"):
            transcript_container = (
                ui.column()
                .classes("w-full gap-2 overflow-auto q-pa-sm")
                .style("max-height:calc(100vh - 380px)")
                .props("id=transcript-scroll")
            )

            # Text chat input
            with ui.row().classes("w-full items-end gap-2 q-mt-sm"):
                chat_input = (
                    ui.textarea(placeholder="Connect to start chatting")
                    .classes("flex-1")
                    .props("outlined dense disable autogrow rows=1")
                )
                chat_send_btn = ui.button(icon="send").props("flat round dense disable")

            # Quick reply chips — chart-3 (blue) for send, chart-5 (brown) for fill
            quick_reply_row = ui.row().classes("w-full gap-1 q-mt-sm flex-wrap")
            with quick_reply_row:
                for qr in _QUICK_REPLIES:
                    action = qr.get("action", "send")
                    if action == "fill":
                        props_str = "unelevated rounded dense size=sm color=chart5 icon=sym_o_edit disable"
                    else:
                        props_str = (
                            "unelevated rounded dense size=sm color=accent disable"
                        )
                    ui.button(qr["label"]).props(
                        props_str + ' title="Connect to enable quick replies"'
                    ).classes("quick-reply-chip")

        # Today's notes — collapsed by default
        with ui.expansion("Notes", icon="notes").classes(
            "w-full notes-expansion"
        ) as notes_exp:
            notes_select = (
                ui.select(options={}, value=None)
                .props("outlined dense")
                .classes("w-full q-mb-sm")
            )
            notes_md = (
                ui.markdown("")
                .classes("w-full")
                .style("overflow-wrap:break-word; word-break:break-word; min-width:0")
            )

    return (
        transcript_container,
        chat_input,
        chat_send_btn,
        quick_reply_row,
        notes_exp,
        notes_select,
        notes_md,
        newsletter_chip_btns,
        newsletter_dropdown,
    )


def _build_mute_fab() -> None:
    """Build the mute floating action button."""
    with ui.page_sticky(position="bottom-left", x_offset=18, y_offset=18).props(
        "id=lk-mute-fab-wrap"
    ).classes("lk-hidden"):
        with ui.button(
            icon="mic_off", on_click=lambda: ui.run_javascript("lkToggleMute()")
        ).props("fab round id=lk-mute-fab").classes(
            f"{theme.component('fab_mic_muted')} {theme.component('fab_mic_text')}"
        ):
            ui.tooltip("Press M to toggle mic mute/unmute")


# ── Page ───────────────────────────────────────────────────────────────────────


@ui.page("/")
async def main_page() -> None:
    """Single-page app: header + left drawer (contents/search) + main content."""

    # Inject LiveKit JS once per page load — must be called before layout elements.
    ui.add_body_html(_AUDIO_WIDGET_JS)

    # Set Quasar theme colors and global CSS overrides.
    ui.colors(**theme.quasar_colors)
    ui.add_css(theme.css)
    ui.add_css(_CSS)
    # Google Font for wordmark
    ui.add_head_html(
        '<link rel="preconnect" href="https://fonts.googleapis.com">'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
        '<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500&display=swap" rel="stylesheet">'
    )
    # Override Quasar's .text-grey inside the same @layer it uses
    ui.add_head_html(
        "<style>@layer quasar_importants {"
        " .text-grey { color: var(--clr-muted-foreground) !important; }"
        " }</style>"
    )

    # ── Layout ────────────────────────────────────────────────────────────────
    drawer = _build_header()

    (
        content_header,
        content_container,
        search_input,
        search_btn,
        sessions_container,
        research_sessions_container,
        preferences_container,
    ) = _build_drawer_contents(drawer)

    # Tabs inside main content area (below header, above content)
    with ui.tabs().classes("w-full").props(
        "dense no-caps align=center inline-label"
    ) as tabs:
        voice_tab = ui.tab("Voice", icon="mic")
        research_tab = ui.tab("Research", icon="science")

    with ui.tab_panels(tabs, value=voice_tab).classes("w-full flex-grow").props(
        "keep-alive"
    ):
        with ui.tab_panel(voice_tab).style("padding: 0"):
            (
                transcript_container,
                chat_input,
                chat_send_btn,
                quick_reply_row,
                notes_exp,
                notes_select,
                notes_md,
                newsletter_chip_btns,
                newsletter_dropdown,
            ) = _build_main_content()

        with ui.tab_panel(research_tab).style("padding: 0"):
            from .research import build_research_panel

            research_panel = build_research_panel()

    _build_mute_fab()

    # ── Search handler ─────────────────────────────────────────────────────────

    # Reuse a single dialog instance to avoid DOM accumulation on repeated searches.
    with ui.dialog() as search_dlg:
        search_dlg_container = (
            ui.card().classes("w-full content-card").style("max-width:min(560px, 90vw)")
        )

    async def run_search() -> None:
        query = search_input.value.strip()
        if not query:
            return
        log.info("Search: %r", query)
        search_btn.props("loading")
        try:
            results = await run.io_bound(vector_store.search, query, n_results=5)
            log.info("Search returned %d results", len(results))
            search_dlg_container.clear()
            with search_dlg_container:
                ui.label(f'Results for "{query}"').classes("text-subtitle1 q-mb-sm")
                if not results:
                    ui.label("No results found.").classes("text-caption text-grey")
                for r in results:
                    with ui.card().classes("w-full q-mb-sm"):
                        ui.link(r.title or r.url, r.url, new_tab=True).classes(
                            "text-body2 text-weight-medium"
                        )
                        ui.label(r.author).classes("text-caption text-grey")
                        preview = r.chunk[:200] + ("…" if len(r.chunk) > 200 else "")
                        ui.label(preview).classes("text-body2").style(
                            "overflow-wrap:break-word; word-break:break-all"
                        )
                ui.button("Close", on_click=search_dlg.close).props("flat").classes(
                    "q-mt-sm"
                )
            search_dlg.open()
        finally:
            search_btn.props(remove="loading")

    search_input.on("keydown.enter.prevent", run_search)
    search_btn.on("click", run_search)

    # ── Chat handler ───────────────────────────────────────────────────────────

    async def send_chat() -> None:
        text = chat_input.value.strip()
        if not text:
            return
        chat_input.set_value("")
        await ui.run_javascript(f"lkSendChat({json.dumps(text)})", timeout=5.0)

    # Enter sends (via emit → Python handler), Shift+Enter inserts newline
    chat_input.on(
        "keydown.enter",
        send_chat,
        js_handler="(e) => { if (e.shiftKey) return; e.preventDefault(); emit(); }",
    )
    chat_send_btn.on("click", send_chat)

    # Wire quick reply chip buttons
    for chip_btn, qr in zip(quick_reply_row, _QUICK_REPLIES):
        action = qr.get("action", "send")

        if action == "fill":

            async def fill_chat(msg: str = qr["message"]) -> None:
                chat_input.set_value(msg)
                chat_input.run_method("focus")

            chip_btn.on("click", fill_chat)
        else:

            async def send_quick_reply(msg: str = qr["message"]) -> None:
                await ui.run_javascript(f"lkSendChat({json.dumps(msg)})", timeout=5.0)

            chip_btn.on("click", send_quick_reply)

    # Wire newsletter shortcut chip buttons
    for chip_btn, nl in zip(newsletter_chip_btns, _NEWSLETTER_CHIPS):

        async def send_newsletter_chip(msg: str = nl["message"]) -> None:
            await ui.run_javascript(f"lkSendChat({json.dumps(msg)})", timeout=5.0)

        chip_btn.on("click", send_newsletter_chip)

    # ── Refresh callbacks ──────────────────────────────────────────────────────

    # ── Content edit dialog ─────────────────────────────────────────────────
    _edit_cid: dict[str, str] = {}
    with ui.dialog() as content_edit_dlg, ui.card().classes("content-card").style(
        "max-width: min(480px, 90vw); width: 100%"
    ):
        ui.label("Edit Content").classes("text-subtitle1 q-mb-sm")
        edit_url_label = (
            ui.label()
            .classes("text-caption text-grey")
            .style("overflow-wrap:break-word; word-break:break-word")
        )
        edit_title = ui.input("Title").classes("w-full").props("outlined dense")
        edit_author = ui.input("Author").classes("w-full").props("outlined dense")
        edit_date = (
            ui.input("Content Date").classes("w-full").props("outlined dense type=date")
        )

        async def _do_content_save() -> None:
            content_edit_dlg.close()
            cid = _edit_cid.get("id")
            if cid is None:
                return
            content_date = (
                date.fromisoformat(edit_date.value) if edit_date.value else None
            )
            await run.io_bound(
                store.update_content_metadata,
                cid,
                title=edit_title.value,
                author=edit_author.value,
                content_date=content_date,
            )
            ui.notify("Saved", type="positive")
            await refresh_contents()

        with ui.row().classes("q-mt-sm justify-end gap-2"):
            ui.button("Cancel", on_click=content_edit_dlg.close).props("flat")
            ui.button("Save", on_click=_do_content_save).props(
                f"unelevated color={theme.component('btn_save')}"
            )

    # ── Content delete confirmation dialog ────────────────────────────────
    _delete_cid: dict[str, str] = {}
    with ui.dialog() as content_delete_dlg, ui.card().classes("content-card").style(
        "max-width: min(420px, 90vw); width: 100%"
    ):
        ui.label("Delete this content?").classes("text-subtitle1")
        delete_label = (
            ui.label()
            .classes("text-caption text-grey")
            .style("overflow-wrap:break-word; word-break:break-word")
        )

        async def _do_content_delete() -> None:
            content_delete_dlg.close()
            cid = _delete_cid.get("id")
            if cid is None:
                return
            await run.io_bound(vector_store.delete_content, cid)
            await run.io_bound(store.delete_content, cid)
            ui.notify("Deleted", type="warning")
            await refresh_contents()

        with ui.row().classes("q-mt-sm justify-end gap-2"):
            ui.button("Cancel", on_click=content_delete_dlg.close).props("flat")
            ui.button("Delete", on_click=_do_content_delete).props(
                f"unelevated color={theme.component('btn_delete')}"
            )

    async def refresh_contents() -> None:
        today = date.today()
        all_today = await run.io_bound(store.get_contents, since=today)
        contents = list(
            reversed([c for c in all_today if c.scrape_status != "pending"])
        )
        total = await run.io_bound(store.count_contents)
        log.debug("Refreshed contents: %d today, %d total", len(contents), total)
        content_container.clear()
        with content_container:
            if not contents:
                content_header.set_text(f"0 today · {total} total")
                with ui.column().classes("w-full items-center q-py-md gap-1"):
                    ui.icon("inbox", size="2rem").classes("text-grey")
                    ui.label("No contents today").classes(
                        "text-caption text-grey text-center"
                    )
                    ui.label(f"{total} total in knowledge base").classes(
                        "text-caption text-grey text-center"
                    )
            else:
                content_header.set_text(f"{len(contents)} today · {total} total")
                for item in contents:
                    with ui.row().classes(
                        "w-full items-center no-wrap gap-1 q-py-xs sidebar-item-row"
                    ):
                        with ui.column().classes("flex-1 gap-0").style("min-width: 0"):
                            ui.link(
                                item.title or item.url or item.content_id,
                                item.url or "#",
                                new_tab=True,
                            ).classes("text-body2").style(
                                "line-height:1.4; overflow-wrap:break-word;"
                                " word-break:break-word"
                            )
                            if item.author:
                                ui.label(item.author).classes("text-caption text-grey")

                        async def _open_edit(c=item) -> None:
                            _edit_cid["id"] = c.content_id
                            edit_url_label.set_text(c.url or c.content_id)
                            edit_title.set_value(c.title or "")
                            edit_author.set_value(c.author or "")
                            edit_date.set_value(
                                c.content_date.isoformat() if c.content_date else ""
                            )
                            content_edit_dlg.open()

                        async def _open_delete(c=item) -> None:
                            _delete_cid["id"] = c.content_id
                            delete_label.set_text(c.title or c.url or c.content_id)
                            content_delete_dlg.open()

                        with ui.button(icon="more_vert").props(
                            'flat round dense size=sm aria-label="Content actions"'
                        ).classes("flex-none").on("click.stop", lambda: None):
                            with ui.menu().classes("action-menu"):
                                ui.menu_item("Edit", on_click=_open_edit).props("dense")
                                ui.menu_item("Delete", on_click=_open_delete).props(
                                    "dense"
                                ).classes("text-negative")

    async def load_notes(date_str: str | None) -> None:
        """Load notes for a specific date."""
        if not date_str:
            return
        p = NOTES_DIR / f"{date_str}_notes.md"
        try:
            content = await run.io_bound(p.read_text)
        except FileNotFoundError:
            content = "*No notes for this date.*"
        notes_md.set_content(content)

    async def refresh_notes() -> None:
        today_str = str(date.today())
        if not NOTES_DIR.exists():
            files = []
        else:
            files = sorted(NOTES_DIR.glob("*_notes.md"), reverse=True)
        log.debug("Refreshed notes: %d found", len(files))
        # Always include today in the dropdown
        options: dict[str, str] = {today_str: "Today"}
        for f in files:
            d = f.stem.removesuffix("_notes")
            if d != today_str:
                options[d] = d
        notes_exp.set_text(f"Notes ({len(files)} total)")
        notes_select.set_options(options)
        current = notes_select.value
        if current not in options:
            notes_select.set_value(today_str)
        await load_notes(notes_select.value)

    notes_select.on_value_change(lambda e: load_notes(e.value))

    async def refresh_sessions(*, page: int = 1) -> None:
        sessions = await run.io_bound(session_store.get_recent_sessions, _SESSIONS_MAX)
        log.debug("Refreshed sessions: %d found", len(sessions))
        if sessions:
            max_page = math.ceil(len(sessions) / _SESSIONS_PER_PAGE)
            page = min(page, max_page)
        sessions_container.clear()
        with sessions_container:
            if not sessions:
                with ui.column().classes("w-full items-center q-py-md gap-1"):
                    ui.icon("history", size="2rem").classes("text-grey")
                    ui.label("No past sessions").classes(
                        "text-caption text-grey text-center"
                    )
            else:
                cards: list[ui.card] = []
                for i, s in enumerate(sessions):
                    label = _format_ts(s.started_at, "%b %d %H:%M", _get_browser_tz())
                    summary = (s.summary or "No summary")[:80]

                    async def show_transcript(
                        sid: str = s.session_id,
                        started: datetime = s.started_at,
                        summary: str | None = s.summary,
                    ) -> None:
                        turns = await run.io_bound(session_store.get_session_turns, sid)
                        with ui.dialog() as dlg, ui.card().classes(
                            "w-full content-card"
                        ).style("max-width:560px"):
                            short_id = (
                                sid.rsplit("-", 1)[-1][:6] if "-" in sid else sid[:6]
                            )
                            ui.label(
                                f"{_format_ts(started, '%b %d, %Y %H:%M', _get_browser_tz())} — {short_id}"
                            ).classes("text-subtitle1 q-mb-sm")
                            with ui.column().classes(
                                "w-full gap-2 overflow-auto q-pa-sm"
                            ).style("max-height:60vh") as dlg_col:
                                if summary:
                                    ui.label(summary).classes(
                                        "text-body2 text-grey q-mb-sm q-pl-sm"
                                    ).style(
                                        "border-left: 3px solid var(--clr-accent); font-style: italic"
                                    )
                                    ui.separator().classes("q-mb-xs")
                                for t in turns:
                                    _add_chat_message(
                                        t.role,
                                        t.content,
                                        _format_ts(
                                            t.timestamp, "%H:%M", _get_browser_tz()
                                        ),
                                        container=dlg_col,
                                    )
                            ui.button("Close", on_click=dlg.close).props(
                                "flat"
                            ).classes("q-mt-sm")
                        dlg.open()

                    async def delete_session(
                        sid: str = s.session_id,
                    ) -> None:
                        with ui.dialog() as confirm, ui.card().classes(
                            "content-card"
                        ).style("max-width: min(420px, 90vw); width: 100%"):
                            ui.label("Delete this session?").classes("text-subtitle1")
                            ui.label("This cannot be undone.").classes(
                                "text-caption text-grey"
                            )
                            with ui.row().classes("q-mt-sm justify-end gap-2"):
                                ui.button("Cancel", on_click=confirm.close).props(
                                    "flat"
                                )

                                async def do_delete(
                                    _page: int = page,
                                ) -> None:
                                    confirm.close()
                                    log.info("Deleting session %s", sid)
                                    await run.io_bound(
                                        session_store.delete_session, sid
                                    )
                                    await run.io_bound(vector_store.delete_session, sid)
                                    log.info("Deleted session %s", sid)
                                    await refresh_sessions(page=_page)

                                ui.button("Delete", on_click=do_delete).props(
                                    f"unelevated color={theme.component('btn_delete')}"
                                )
                        confirm.open()

                    card = (
                        ui.card()
                        .classes("w-full q-pa-sm cursor-pointer")
                        .props("flat bordered")
                        .on("click", show_transcript)
                    )
                    start = (page - 1) * _SESSIONS_PER_PAGE
                    end = start + _SESSIONS_PER_PAGE
                    card.set_visibility(start <= i < end)
                    with card:
                        with ui.row().classes("w-full items-center no-wrap"):
                            with ui.column().classes("flex-1 gap-0"):
                                ui.label(label).classes("text-body2 text-weight-medium")
                                ui.label(summary).classes(
                                    "text-caption text-grey gt-xs"
                                )
                            ui.button(icon="delete", on_click=delete_session).props(
                                'flat round dense size=sm aria-label="Delete session"'
                            ).classes("pref-delete-btn").on("click.stop", lambda: None)
                    cards.append(card)

                if len(sessions) > _SESSIONS_PER_PAGE:
                    total_pages = math.ceil(len(sessions) / _SESSIONS_PER_PAGE)

                    def on_page_change(e: events.ValueChangeEventArguments) -> None:
                        page = e.value
                        start = (page - 1) * _SESSIONS_PER_PAGE
                        end = start + _SESSIONS_PER_PAGE
                        for idx, c in enumerate(cards):
                            c.set_visibility(start <= idx < end)

                    ui.pagination(
                        1, total_pages, value=page, on_change=on_page_change
                    ).props("dense size=sm").classes("q-mt-sm justify-center")

                n = len(sessions)
                if n >= _SESSIONS_MAX:
                    ui.label(f"Showing {n} most recent sessions").classes(
                        "text-caption text-grey text-center q-mt-xs"
                    )
                else:
                    ui.label(f"{n} session{'s' if n != 1 else ''}").classes(
                        "text-caption text-grey text-center q-mt-xs"
                    )

    async def refresh_research_sessions(*, page: int = 1) -> None:
        from knowledge import research_store

        try:
            previews = await run.io_bound(
                research_store.get_recent_sessions_with_preview, _RESEARCH_MAX
            )
        except Exception:
            log.debug("research sidebar: failed to load sessions", exc_info=True)
            previews = []

        if previews:
            max_page = math.ceil(len(previews) / _RESEARCH_PER_PAGE)
            page = min(page, max_page)
        research_sessions_container.clear()
        with research_sessions_container:
            if not previews:
                with ui.column().classes("w-full items-center q-py-md gap-2"):
                    ui.icon("science", size="2rem").classes("text-grey")
                    ui.label("No research history").classes(
                        "text-caption text-grey text-center"
                    )
            else:
                cards: list[ui.card] = []
                for i, p in enumerate(previews):
                    sid = p.research_session_id
                    # Title: first user question
                    fq = p.first_question
                    title = (
                        fq[:50] + "…" if fq and len(fq) > 50 else fq or "Empty session"
                    )
                    # Subtitle: date + article title
                    subtitle = _format_ts(
                        p.updated_at, "%b %d %H:%M", _get_browser_tz()
                    )
                    if p.article_title:
                        subtitle += f" — {p.article_title[:30]}"

                    async def on_click(
                        _sid: str = sid,
                    ) -> None:
                        await research_panel.load_session(_sid)
                        tabs.set_value(research_tab)

                    async def delete_research(
                        _sid: str = sid,
                        _page: int = page,
                    ) -> None:
                        with ui.dialog() as confirm, ui.card().classes(
                            "content-card"
                        ).style("max-width: min(420px, 90vw); width: 100%"):
                            ui.label("Delete this research session?").classes(
                                "text-subtitle1"
                            )
                            ui.label("This cannot be undone.").classes(
                                "text-caption text-grey"
                            )
                            with ui.row().classes("q-mt-sm justify-end gap-2"):
                                ui.button("Cancel", on_click=confirm.close).props(
                                    "flat"
                                )

                                async def do_delete() -> None:
                                    confirm.close()
                                    await run.io_bound(
                                        research_store.delete_session, _sid
                                    )
                                    await refresh_research_sessions(page=_page)

                                ui.button("Delete", on_click=do_delete).props(
                                    f"unelevated color={theme.component('btn_delete')}"
                                )
                        confirm.open()

                    card = (
                        ui.card()
                        .classes("w-full q-pa-sm cursor-pointer")
                        .props("flat bordered")
                        .on("click", on_click)
                    )
                    start = (page - 1) * _RESEARCH_PER_PAGE
                    end = start + _RESEARCH_PER_PAGE
                    card.set_visibility(start <= i < end)
                    with card:
                        with ui.row().classes("w-full items-center no-wrap").style(
                            "overflow: hidden"
                        ):
                            with ui.column().classes("flex-1 gap-0").style(
                                "min-width: 0; overflow: hidden"
                            ):
                                ui.label(title).classes(
                                    "text-body2 text-weight-medium"
                                ).style(
                                    "overflow: hidden; text-overflow: ellipsis;"
                                    " white-space: nowrap"
                                )
                                ui.label(subtitle).classes(
                                    "text-caption text-grey gt-xs"
                                ).style(
                                    "overflow: hidden; text-overflow: ellipsis;"
                                    " white-space: nowrap"
                                )
                            ui.button(icon="delete", on_click=delete_research).props(
                                'flat round dense size=sm aria-label="Delete session"'
                            ).classes("pref-delete-btn").on("click.stop", lambda: None)
                    cards.append(card)

                if len(previews) > _RESEARCH_PER_PAGE:
                    total_pages = math.ceil(len(previews) / _RESEARCH_PER_PAGE)

                    def on_page_change(e: events.ValueChangeEventArguments) -> None:
                        pg = e.value
                        s = (pg - 1) * _RESEARCH_PER_PAGE
                        e2 = s + _RESEARCH_PER_PAGE
                        for idx, c in enumerate(cards):
                            c.set_visibility(s <= idx < e2)

                    ui.pagination(
                        1, total_pages, value=page, on_change=on_page_change
                    ).props("dense size=sm").classes("q-mt-sm justify-center")

                n = len(previews)
                ui.label(f"{n} session{'s' if n != 1 else ''}").classes(
                    "text-caption text-grey text-center q-mt-xs"
                )

    # Reusable confirmation dialog for preference deletion
    with ui.dialog() as pref_confirm_dlg, ui.card().classes("content-card").style(
        "max-width: min(420px, 90vw); width: 100%"
    ):
        pref_confirm_label = ui.label().classes("text-subtitle1")
        pref_confirm_text = (
            ui.label()
            .classes("text-body2 text-grey")
            .style("overflow-wrap: break-word; word-break: break-word")
        )
        _pref_to_delete: dict[str, int] = {}

        async def _do_pref_delete() -> None:
            pref_confirm_dlg.close()
            pref_id = _pref_to_delete.get("id")
            if pref_id is not None:
                await run.io_bound(session_store.remove_preference, pref_id)
                await refresh_preferences()

        with ui.row().classes("q-mt-sm justify-end gap-2"):
            ui.button("Cancel", on_click=pref_confirm_dlg.close).props("flat")
            ui.button("Delete", on_click=_do_pref_delete).props(
                f"unelevated color={theme.component('btn_delete')}"
            )

    async def refresh_preferences() -> None:
        prefs = await run.io_bound(session_store.list_preferences)
        preferences_container.clear()
        with preferences_container:
            if not prefs:
                with ui.column().classes("w-full items-center q-py-md gap-1"):
                    ui.icon("tune", size="2rem").classes("text-grey")
                    ui.label("No preferences set").classes(
                        "text-caption text-grey text-center"
                    )
            else:
                for pref in prefs:

                    async def delete_pref(
                        p: int = pref.id, t: str = pref.instruction
                    ) -> None:
                        _pref_to_delete["id"] = p
                        pref_confirm_label.set_text("Delete this preference?")
                        pref_confirm_text.set_text(t)
                        pref_confirm_dlg.open()

                    with ui.row().classes(
                        "w-full items-center no-wrap gap-1 q-py-xs q-px-xs sidebar-item-row"
                    ):
                        with ui.column().classes("flex-1 gap-0").style("min-width: 0"):
                            ui.label(pref.instruction).classes("text-caption").style(
                                "overflow-wrap: break-word; word-break: break-word"
                            )
                            ui.label(
                                _format_ts(
                                    pref.created_at, "%b %d, %Y", _get_browser_tz()
                                )
                            ).classes("text-caption text-grey").style(
                                "font-size: 0.65rem"
                            )
                        ui.button(icon="delete", on_click=delete_pref).props(
                            'flat round dense size=sm aria-label="Delete preference"'
                        ).classes("pref-delete-btn").on("click.stop", lambda: None)
                    ui.separator().classes("q-my-xs").classes("separator-subtle")

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _scroll_transcript() -> None:
        ui.run_javascript(
            "const el = document.getElementById('transcript-scroll');"
            "if (el) el.scrollTop = el.scrollHeight;"
        )

    def _add_chat_message(
        role: str, text: str, stamp: str, *, container: ui.column | None = None
    ) -> None:
        target = container or transcript_container
        is_user = role == "user"
        is_tool = role == "tool_call"
        with target:
            if is_tool:
                with ui.element("div").classes(
                    "q-px-xs q-py-none text-caption text-grey"
                ).style(
                    "border-left:2px solid var(--clr-accent);"
                    " padding-left:6px; display:flex; align-items:start;"
                    " gap:4px; width:100%; margin-top:-4px;"
                    " line-height:1.2"
                ).props(
                    'aria-label="Tool call"'
                ):
                    ui.icon("build", size="13px").style(
                        "color: var(--clr-accent)"
                    ).props('aria-hidden="true"').style("margin-top:1px; flex-shrink:0")
                    ui.label(text).style(
                        "font-family:monospace; font-size:0.7rem;"
                        " word-break:break-all; overflow-wrap:anywhere;"
                        " min-width:0; flex:1;"
                        " display:-webkit-box; -webkit-line-clamp:4;"
                        " -webkit-box-orient:vertical; overflow:hidden"
                    )
            else:
                cls = "chat-msg-user" if is_user else "chat-msg-assistant"
                ui.chat_message(
                    text=text,
                    name="Assistant" if not is_user else "You",
                    stamp=stamp,
                    sent=is_user,
                ).classes(cls)

    # ── WebSocket push handlers ────────────────────────────────────────────

    def on_transcript(e) -> None:  # type: ignore[no-untyped-def]
        """Called instantly when JS emits a final transcript segment."""
        role = e.args.get("role", "user")
        text = e.args.get("text", "").strip()
        if not text:
            return
        _add_chat_message(
            role,
            text,
            _format_ts(datetime.now(tz=timezone.utc), "%H:%M", _get_browser_tz()),
        )
        _scroll_transcript()

    def on_lk_status(e) -> None:  # type: ignore[no-untyped-def]
        """Update chat input and transcript when LiveKit connects/disconnects."""
        if e.args.get("connected"):
            chat_input.props(remove="disable")
            chat_input.props('placeholder="Type a message…"')
            chat_send_btn.props(remove="disable")
            for chip_btn, qr in zip(quick_reply_row, _QUICK_REPLIES):
                chip_btn.props(remove="disable")
                chip_btn.props(f'title="{qr["message"]}"')
            newsletter_dropdown.props(remove="disable")
        else:
            chat_input.props(add="disable")
            chat_input.props('placeholder="Connect to start chatting"')
            chat_send_btn.props(add="disable")
            for chip_btn in quick_reply_row:
                chip_btn.props(add="disable")
                chip_btn.props('title="Connect to enable quick replies"')
            newsletter_dropdown.props(add="disable")
            # Only clear transcript on explicit user disconnect, not on page refresh.
            if e.args.get("explicit"):
                transcript_container.clear()

    async def on_lk_restore(e) -> None:  # type: ignore[no-untyped-def]
        """Restore transcript from session_store when auto-reconnecting after a page refresh."""
        room_name = e.args.get("room", "")
        if not room_name:
            return
        # Clear BEFORE the async DB call to avoid wiping messages that arrive
        # during the await (e.g. agent greeting on rejoin).
        transcript_container.clear()
        # The agent uses the room name as session_id.
        turns = await run.io_bound(session_store.get_session_turns, room_name)
        if not turns:
            return
        log.info("Restoring %d transcript turns for room %s", len(turns), room_name)
        for t in turns:
            _add_chat_message(
                t.role, t.content, _format_ts(t.timestamp, "%H:%M", _get_browser_tz())
            )
        _scroll_transcript()

    async def on_tz_ready(e) -> None:  # type: ignore[no-untyped-def]
        """Store browser timezone and re-render timestamp-bearing lists."""
        tz = e.args.get("tz", "")
        if not tz:
            return
        app.storage.tab["tz"] = tz
        await refresh_sessions()
        await refresh_research_sessions()
        await refresh_preferences()

    ui.on("transcript", on_transcript)
    ui.on("lk_status", on_lk_status)
    ui.on("lk_restore", on_lk_restore)
    ui.on("tz_ready", on_tz_ready)

    # Detect browser timezone and emit to Python — fires once per page load.
    # Stored in app.storage.tab (server-side, per-tab). On first render timestamps
    # show UTC; once tz_ready fires (~50ms), lists re-render with local time.
    ui.run_javascript(
        "emitEvent('tz_ready', { tz: Intl.DateTimeFormat().resolvedOptions().timeZone })"
    )

    # Initial load
    await refresh_contents()
    await refresh_notes()
    await refresh_sessions()
    await refresh_research_sessions()
    await refresh_preferences()

    # Timers — scoped to this client connection by NiceGUI (auto-cleaned on disconnect).
    ui.timer(10.0, refresh_notes)
    ui.timer(30.0, refresh_sessions)
    ui.timer(60.0, refresh_research_sessions)
    ui.timer(120.0, refresh_preferences)
    ui.timer(60.0, refresh_contents)
