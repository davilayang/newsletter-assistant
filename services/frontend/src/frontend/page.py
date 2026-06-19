# src/frontend/page.py
# NiceGUI page layout, refresh callbacks, and timers.

import asyncio
import functools
import html
import json
import logging
import math

from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.config_loaders import load_quick_replies, load_subscriptions
from core.notes import NOTES_DIR
from core.relations import load_relations
from nicegui import app, events, run, ui

from . import data
from .livekit_widget import _AUDIO_WIDGET_HTML, _AUDIO_WIDGET_JS
from .theme import theme
from .ui_helpers import (
    ENTER_TO_SEND_JS,
    MARKDOWN_EXTRAS,
    add_chat_message,
    confirm_delete_dialog,
    drawer_section,
    parse_flexible_date,
    scroll_to_bottom,
)

log = logging.getLogger(__name__)


def _ui_safe(fn):  # type: ignore[no-untyped-def]
    """Decorator: silently skip if NiceGUI UI elements were torn down (client disconnected).

    NiceGUI's ui.timer checks parent containers before firing (issue #1500),
    but edge cases during the reconnect_timeout window can still reach callbacks
    whose slot parents were deleted — raising RuntimeError. This decorator
    catches NiceGUI-specific RuntimeErrors (containing "deleted" or "slot")
    and re-raises all others to avoid masking unrelated errors.
    """

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):  # type: ignore[no-untyped-def]
        try:
            return await fn(*args, **kwargs)
        except RuntimeError as exc:
            msg = str(exc).lower()
            if "deleted" in msg or "slot" in msg:
                log.debug("UI torn down during %s — skipping", fn.__name__)
            else:
                raise

    return wrapper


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
    return load_quick_replies()


def _load_newsletter_chips() -> list[dict[str, str]]:
    """Derive newsletter shortcut chip data from subscriptions.yaml."""
    registry = load_subscriptions()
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

# Profile section — relation display order and labels.
# Single source of truth: config/relations.yaml (loaded via core.relations).
# User-facing — never show "fact"/"facet"/"triplet" anywhere.
_RELATIONS = load_relations()
_PROFILE_RELATIONS: list[tuple[str, str]] = [(r.key, r.label) for r in _RELATIONS]
_RELATION_OPTIONS: dict[str, str] = {rel: label for rel, label in _PROFILE_RELATIONS}
_RELATION_BY_KEY = {r.key: r for r in _RELATIONS}


def _placeholder_for(rel_key: str) -> str:
    """First example for a relation, or a generic fallback."""
    rel = _RELATION_BY_KEY.get(rel_key)
    if rel and rel.examples:
        return f"e.g. {rel.examples[0]}"
    return "Enter text…"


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
) -> tuple[
    ui.label,
    ui.column,
    ui.input,
    ui.button,
    ui.column,
    ui.column,
    ui.row,
    ui.column,
]:
    """Build the drawer contents: article list, search, sessions, researches, and profile. Returns refs."""
    with drawer:
        content_header = ui.label("0 today · 0 total").classes(
            "text-subtitle1 text-weight-bold q-mb-sm"
        )
        content_container = ui.column().classes("w-full gap-1")

        drawer_section("Search")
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

        drawer_section("Past Sessions")
        sessions_container = ui.column().classes("w-full gap-1")

        drawer_section("Research History")
        research_sessions_container = ui.column().classes("w-full gap-1")

        drawer_section("Profile")
        # Action row for the Add button — populated once after dialogs are built
        # in main_page(). Lives outside profile_container so it survives refresh
        # cycles instead of being re-rendered with the facts list each time.
        profile_actions = ui.row().classes("w-full q-mb-xs")
        profile_container = ui.column().classes("w-full gap-1")

    return (
        content_header,
        content_container,
        search_input,
        search_btn,
        sessions_container,
        research_sessions_container,
        profile_actions,
        profile_container,
    )


def _build_main_content() -> (
    tuple[
        ui.column,
        ui.input,
        ui.button,
        ui.button,
        ui.row,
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

            # Text chat input + inline mic toggle
            with ui.row().classes("w-full items-end gap-2 q-mt-sm"):
                chat_input = (
                    ui.textarea(placeholder="Connect to start chatting")
                    .classes("flex-1")
                    .props("outlined dense disable autogrow rows=1")
                )
                mic_btn = (
                    ui.button(
                        icon="mic_off",
                        on_click=lambda: ui.run_javascript("lkToggleMute()"),
                    )
                    .props("flat round dense disable id=lk-mic-btn")
                    .tooltip("Press M to toggle mic")
                )
                chat_send_btn = (
                    ui.button(icon="send")
                    .props("flat round dense disable")
                    .classes("chat-send-btn")
                )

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

            # Dynamic follow-up suggestion chips — populated by the
            # `followups` event the agent pushes after a successful
            # extraction (see _publish_followups in agent/tools/_common.py).
            # Hidden until the first event arrives so the row reserves
            # no vertical space.
            followup_row = ui.row().classes(
                "w-full gap-1 q-mt-xs flex-wrap items-center"
            )
            followup_row.set_visibility(False)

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
                ui.markdown("", extras=MARKDOWN_EXTRAS)
                .classes("w-full")
                .style("overflow-wrap:break-word; word-break:break-word; min-width:0")
            )

    return (
        transcript_container,
        chat_input,
        chat_send_btn,
        mic_btn,
        quick_reply_row,
        followup_row,
        notes_exp,
        notes_select,
        notes_md,
        newsletter_chip_btns,
        newsletter_dropdown,
    )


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
    # PWA manifest + theme
    ui.add_head_html('<link rel="manifest" href="/manifest.json">')
    ui.add_head_html('<meta name="theme-color" content="#1d1d1d">')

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
        profile_actions,
        profile_container,
    ) = _build_drawer_contents(drawer)

    # Tabs inside main content area (below header, above content)
    with ui.tabs().classes("w-full").props(
        "dense no-caps align=center inline-label"
    ) as tabs:
        voice_tab = ui.tab("Voice", icon="mic")
        research_tab = ui.tab("Research", icon="science")
        briefs_tab = ui.tab("Briefs", icon="description")

    with ui.tab_panels(tabs, value=voice_tab).classes("w-full flex-grow").props(
        "keep-alive"
    ):
        with ui.tab_panel(voice_tab).style("padding: 0"):
            (
                transcript_container,
                chat_input,
                chat_send_btn,
                mic_btn,
                quick_reply_row,
                followup_row,
                notes_exp,
                notes_select,
                notes_md,
                newsletter_chip_btns,
                newsletter_dropdown,
            ) = _build_main_content()

        with ui.tab_panel(research_tab).style("padding: 0"):
            from .research import build_research_panel

            research_panel = build_research_panel()

        with ui.tab_panel(briefs_tab).style("padding: 0"):
            from .briefs_panel import build_briefs_panel

            def _open_brief_in_research(brief) -> None:  # noqa: ANN001
                asyncio.create_task(research_panel.attach_brief(brief))
                tabs.set_value(research_tab)

            briefs_panel = build_briefs_panel(
                on_open_in_research=_open_brief_in_research
            )

    # Reload briefs list when tab activates (filesystem may have new briefs
    # written by the voice agent since last visit; no live event bus).
    def _on_tab_change(e) -> None:  # noqa: ANN001
        if e.value == "Briefs":
            asyncio.create_task(briefs_panel.reload())

    tabs.on_value_change(_on_tab_change)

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
            results = await data.search_knowledge(query, n_results=5)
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
        js_handler=ENTER_TO_SEND_JS,
    )
    chat_send_btn.on("click", send_chat)

    # Wire quick reply chip buttons
    for chip_btn, qr in zip(quick_reply_row, _QUICK_REPLIES, strict=True):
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
    for chip_btn, nl in zip(newsletter_chip_btns, _NEWSLETTER_CHIPS, strict=True):

        async def send_newsletter_chip(msg: str = nl["message"]) -> None:
            await ui.run_javascript(f"lkSendChat({json.dumps(msg)})", timeout=5.0)

        chip_btn.on("click", send_newsletter_chip)

    # ── Follow-up chip suggestions ─────────────────────────────────────────────
    # The agent emits a `followups` event right after a successful fetch +
    # extraction. Payload: { content_id, questions: list[str] }. Each
    # question becomes a clickable chip; clicking sends the *full* question
    # over the chat channel, regardless of how the label is truncated.

    _FOLLOWUP_LABEL_MAX = 48  # chars before "…" — leaves room beside the icon on mobile

    @_ui_safe
    async def on_followups(e: events.GenericEventArguments) -> None:
        questions = list(e.args.get("questions") or [])
        followup_row.clear()
        if not questions:
            followup_row.set_visibility(False)
            return
        with followup_row:
            ui.icon("help_outline").classes("followup-row-icon text-secondary").tooltip(
                "Suggested follow-ups"
            )
            for q in questions:
                label = (
                    q
                    if len(q) <= _FOLLOWUP_LABEL_MAX
                    else q[: _FOLLOWUP_LABEL_MAX - 1].rstrip() + "…"
                )
                btn = (
                    ui.button(label)
                    .props("outline rounded dense size=sm color=secondary")
                    .props(f'aria-label="{html.escape(q, quote=True)}"')
                    .classes("followup-chip")
                )
                btn.tooltip(q)

                async def send_followup(msg: str = q) -> None:
                    await ui.run_javascript(
                        f"lkSendChat({json.dumps(msg)})", timeout=5.0
                    )

                btn.on("click", send_followup)
        followup_row.set_visibility(True)

    ui.on("followups", on_followups)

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
            ui.date_input("Content Date").classes("w-full").props("outlined dense")
        )
        edit_date.picker.props("minimal")

        async def _do_content_save() -> None:
            cid = _edit_cid.get("id")
            if cid is None:
                return
            try:
                content_date = parse_flexible_date(edit_date.value)
            except (ValueError, OverflowError):
                ui.notify(
                    f"Unrecognised date: '{edit_date.value}'",
                    type="negative",
                )
                return
            content_edit_dlg.close()
            await data.update_content_metadata(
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

    async def _do_content_delete() -> None:
        cid = _delete_cid.get("id")
        if cid is None:
            return
        await data.delete_content(cid)
        ui.notify("Deleted", type="warning")
        await refresh_contents()

    content_delete_dlg, _, delete_label = confirm_delete_dialog(
        _do_content_delete, title="Delete this content?"
    )
    delete_label.style("overflow-wrap:break-word; word-break:break-word")

    @_ui_safe
    async def refresh_contents() -> None:
        today = date.today()
        all_today = await data.get_contents(since=today)
        contents = list(
            reversed([c for c in all_today if c.scrape_status != "pending"])
        )
        total = await data.count_contents()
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

    @_ui_safe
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

    @_ui_safe
    async def refresh_sessions(*, page: int = 1) -> None:
        sessions = await data.get_recent_sessions(_SESSIONS_MAX)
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
                        turns = await data.get_session_turns(sid)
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
                        async def do_delete(_page: int = page) -> None:
                            log.info("Deleting session %s", sid)
                            await data.delete_session(sid)
                            log.info("Deleted session %s", sid)
                            await refresh_sessions(page=_page)

                        dlg, _, _ = confirm_delete_dialog(
                            do_delete, title="Delete this session?"
                        )
                        dlg.open()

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

    @_ui_safe
    async def refresh_research_sessions(*, page: int = 1) -> None:
        try:
            previews = await data.get_research_previews(_RESEARCH_MAX)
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
                        async def do_delete() -> None:
                            await data.delete_research_session(_sid)
                            await refresh_research_sessions(page=_page)

                        dlg, _, _ = confirm_delete_dialog(
                            do_delete, title="Delete this research session?"
                        )
                        dlg.open()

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
                                    "text-body2 text-weight-medium text-ellipsis"
                                )
                                ui.label(subtitle).classes(
                                    "text-caption text-grey gt-xs text-ellipsis"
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

    # ── Profile (facts) section ──────────────────────────────────────────────
    # Relation order and labels are module-level: see _PROFILE_RELATIONS / _RELATION_OPTIONS.
    # Row layout + action menu mirrors the articles list pattern (above):
    # `sidebar-item-row` for the row, single `more_vert` button → ui.menu with
    # Edit + Delete items. Delete styled `text-negative` for destructive affordance.

    # Add fact dialog
    # ui.textarea + autogrow grows vertically as the user types instead of
    # scrolling horizontally. input-style caps growth at ~6 lines (9em ≈
    # 6 × 1.5em) before showing an internal scrollbar; rows=2 sets the
    # initial height. Dialog widened to 520px so 2 lines of a ~120-char
    # fact don't wrap to 3 prematurely.
    with ui.dialog() as profile_add_dlg, ui.card().classes("content-card").style(
        "max-width: min(520px, 90vw); width: 100%"
    ):
        ui.label("Add to Profile").classes("text-subtitle1")
        profile_add_input = (
            ui.textarea(placeholder=_placeholder_for("role"))
            .classes("w-full")
            .props(
                'outlined dense autogrow rows="2" '
                'input-style="max-height: 9em; overflow-y: auto"'
            )
        )
        profile_add_relation = (
            ui.select(
                options=_RELATION_OPTIONS,
                label="Category",
                value="role",
            )
            .classes("w-full")
            .props("outlined dense")
        )

        def _sync_add_placeholder() -> None:
            rel = profile_add_relation.value or "role"
            profile_add_input.props(f'placeholder="{_placeholder_for(rel)}"')

        profile_add_relation.on_value_change(lambda _e: _sync_add_placeholder())

        def _reset_add_dialog() -> None:
            """Reset both input and category back to defaults on close/cancel."""
            profile_add_input.set_value("")
            profile_add_relation.set_value("role")
            _sync_add_placeholder()

        async def _do_profile_add() -> None:
            text = (profile_add_input.value or "").strip()
            relation = profile_add_relation.value or "role"
            if not text:
                return
            profile_add_dlg.close()
            try:
                await data.add_fact(relation=relation, text=text)
            except Exception:
                log.exception("add_fact failed: relation=%s text=%r", relation, text)
                ui.notify(
                    "Couldn't save profile entry — please try again", type="negative"
                )
            finally:
                _reset_add_dialog()
                await refresh_profile()

        def _cancel_add() -> None:
            _reset_add_dialog()
            profile_add_dlg.close()

        with ui.row().classes("q-mt-sm justify-end gap-2"):
            ui.button("Cancel", on_click=_cancel_add).props("flat")
            ui.button("Save", on_click=_do_profile_add).props(
                f"unelevated color={theme.component('btn_save')}"
            )

    # Edit fact dialog. Title is dynamic (e.g. "Edit Role") so the user sees
    # which category they're editing. Relation cannot be changed in Phase 1 —
    # the read-only category line at the top makes that clear without
    # explaining the architectural reason.
    _fact_to_edit: dict[str, int] = {}

    with ui.dialog() as profile_edit_dlg, ui.card().classes("content-card").style(
        "max-width: min(520px, 90vw); width: 100%"
    ):
        profile_edit_title = ui.label("Edit Profile Entry").classes("text-subtitle1")
        profile_edit_category = ui.label("").classes("text-caption text-grey")
        profile_edit_input = (
            ui.textarea(placeholder="Updated text")
            .classes("w-full")
            .props(
                'outlined dense autogrow rows="2" '
                'input-style="max-height: 9em; overflow-y: auto"'
            )
        )

        async def _do_profile_edit() -> None:
            fact_id = _fact_to_edit.get("id")
            text = (profile_edit_input.value or "").strip()
            if fact_id is None or not text:
                return
            profile_edit_dlg.close()
            try:
                await data.update_fact(fact_id, text=text)
            except Exception:
                log.exception("update_fact failed: id=%s text=%r", fact_id, text)
                ui.notify(
                    "Couldn't update profile entry — please try again", type="negative"
                )
            finally:
                await refresh_profile()

        with ui.row().classes("q-mt-sm justify-end gap-2"):
            ui.button("Cancel", on_click=profile_edit_dlg.close).props("flat")
            ui.button("Save", on_click=_do_profile_edit).props(
                f"unelevated color={theme.component('btn_save')}"
            )

    # Delete confirmation dialog for facts. The confirm subtitle shows
    # "Category: text" so the user can disambiguate when the same object
    # text appears under two relations.
    _fact_to_delete: dict[str, int] = {}

    async def _do_fact_delete() -> None:
        fact_id = _fact_to_delete.get("id")
        if fact_id is None:
            return
        try:
            await data.remove_fact(fact_id)
        except Exception:
            log.exception("remove_fact failed: id=%s", fact_id)
            ui.notify(
                "Couldn't remove profile entry — please try again", type="negative"
            )
        finally:
            await refresh_profile()

    fact_confirm_dlg, fact_confirm_label, fact_confirm_text = confirm_delete_dialog(
        _do_fact_delete, title="Delete this profile entry?"
    )
    fact_confirm_text.style("overflow-wrap: break-word; word-break: break-word")

    # Populate the Add button into the action row (built once at drawer time;
    # NOT inside refresh_profile so it survives every refresh cycle).
    with profile_actions:
        ui.button("Add", icon="add", on_click=profile_add_dlg.open).props(
            "unelevated dense size=sm"
        )

    @_ui_safe
    async def refresh_profile() -> None:
        facts = await data.list_facts()
        profile_container.clear()
        with profile_container:
            # Group facts by relation
            by_relation: dict[str, list] = {rel: [] for rel, _ in _PROFILE_RELATIONS}
            for fact in facts:
                if fact.relation in by_relation:
                    by_relation[fact.relation].append(fact)

            any_facts = any(v for v in by_relation.values())

            if not any_facts:
                with ui.column().classes("w-full items-center q-py-md gap-1"):
                    ui.icon("person_outline", size="2rem").classes("text-grey")
                    ui.label(
                        "No profile entries yet. Say ‘remember I’m…’ or add via this drawer."
                    ).classes("text-caption text-grey text-center").style(
                        "overflow-wrap: break-word; word-break: break-word"
                    )
                return

            for rel, label in _PROFILE_RELATIONS:
                group = by_relation[rel]
                if not group:
                    continue
                # Sub-category label — visually subordinate to the section
                # header (which keeps the accent left-bar). Muted colour +
                # small-caps + extra top margin makes group boundaries scan
                # as nested-inside-Profile rather than peer sections.
                sub_label = ui.label(label).classes(
                    "text-caption text-weight-medium text-grey "
                    "profile-subcategory-label q-mt-md q-mb-xs"
                )
                rel_meta = _RELATION_BY_KEY.get(rel)
                if rel_meta and rel_meta.description:
                    sub_label.tooltip(rel_meta.description)
                for fact in group:

                    async def _open_edit(
                        fid: int = fact.id,
                        txt: str = fact.object,
                        category: str = label,
                        rel_key: str = rel,
                    ) -> None:
                        _fact_to_edit["id"] = fid
                        profile_edit_title.set_text(f"Edit {category}")
                        profile_edit_category.set_text(f"Category: {category}")
                        profile_edit_input.props(
                            f'placeholder="{_placeholder_for(rel_key)}"'
                        )
                        profile_edit_input.set_value(txt)
                        profile_edit_dlg.open()

                    async def _open_delete(
                        fid: int = fact.id,
                        txt: str = fact.object,
                        category: str = label,
                    ) -> None:
                        _fact_to_delete["id"] = fid
                        fact_confirm_label.set_text(
                            f"Delete this {category[:-1].lower()}?"
                        )
                        fact_confirm_text.set_text(f"{category}: {txt}")
                        fact_confirm_dlg.open()

                    # Row layout matches the articles list pattern (line ~620):
                    # text on the left, single more_vert action menu on the right.
                    with ui.row().classes(
                        "w-full items-center no-wrap gap-1 q-py-xs sidebar-item-row"
                    ):
                        with ui.column().classes("flex-1 gap-0").style("min-width: 0"):
                            ui.label(fact.object).classes("text-caption").style(
                                "overflow-wrap: break-word; word-break: break-word"
                            )
                        with ui.button(icon="more_vert").props(
                            'flat round dense size=sm aria-label="Profile entry actions"'
                        ).classes("flex-none").on("click.stop", lambda: None):
                            with ui.menu().classes("action-menu"):
                                ui.menu_item("Edit", on_click=_open_edit).props("dense")
                                ui.menu_item("Delete", on_click=_open_delete).props(
                                    "dense"
                                ).classes("text-negative")

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _scroll_transcript() -> None:
        scroll_to_bottom("transcript-scroll")

    def _add_chat_message(
        role: str, text: str, stamp: str, *, container: ui.column | None = None
    ) -> None:
        add_chat_message(role, text, stamp, container=container or transcript_container)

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
            chat_send_btn.props(remove="disable").props("color=secondary")
            mic_btn.props(remove="disable")
            for chip_btn, qr in zip(quick_reply_row, _QUICK_REPLIES, strict=True):
                chip_btn.props(remove="disable")
                chip_btn.props(f'title="{qr["message"]}"')
            newsletter_dropdown.props(remove="disable")
        else:
            chat_input.props(add="disable")
            chat_input.props('placeholder="Connect to start chatting"')
            chat_send_btn.props(add="disable").props(remove="color")
            mic_btn.props(add="disable")
            for chip_btn in quick_reply_row:
                chip_btn.props(add="disable")
                chip_btn.props('title="Connect to enable quick replies"')
            newsletter_dropdown.props(add="disable")
            followup_row.clear()
            followup_row.set_visibility(False)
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
        turns = await data.get_session_turns(room_name)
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
        await refresh_profile()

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
    await refresh_profile()

    # Timers — scoped to this client connection by NiceGUI.
    # NiceGUI checks the parent container before firing callbacks (issue #1500),
    # so timers auto-stop when elements are deleted on disconnect. The @_ui_safe
    # decorator is defense-in-depth for edge cases during the reconnect window.
    ui.timer(10.0, refresh_notes)
    ui.timer(30.0, refresh_sessions)
    ui.timer(60.0, refresh_research_sessions)
    ui.timer(30.0, refresh_profile)
    ui.timer(60.0, refresh_contents)
