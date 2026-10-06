# src/frontend/briefs_panel.py
# Briefs tab — list of YAML-frontmatter briefs the voice agent wrote
# during reception turns. Detail pane toggles between read-mode and inline
# edit-mode in-place (no modal); a status chip menu covers the most common
# mutation ("mark done") without entering edit mode at all.

import asyncio
import json
import logging

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from core.briefs import BriefRow
from nicegui import ui

from frontend import data
from frontend.list_detail_panel import (
    FilterChip,
    ListDetailConfig,
    ListDetailPanel,
    build_list_detail_panel,
)
from frontend.ui_helpers import copy_chip

log = logging.getLogger(__name__)

# Map brief status → CSS class names backed by Doom-64 oklch theme tokens
# (defined in styles.css). Three states (past-participle tense):
#   drafted = agent wrote it, awaiting user — `--clr-secondary` (sickly green)
#   done    = user finished it             — `--clr-muted-foreground` (mid-grey)
#   dropped = user won't pursue it         — `--clr-chart-5` (warm brown)
# Doom-64 `--clr-primary` (blood red) reserved for save commits + destructive;
# `--clr-destructive` (orange) reserved for actual errors.
_STATUS_CLASSES: dict[str, str] = {
    "drafted": "brief-chip-drafted",
    "done": "brief-chip-done",
    "dropped": "brief-chip-dropped",
}

_STATUS_OUTLINE_CLASSES: dict[str, str] = {
    "drafted": "brief-chip-drafted-outline",
    "done": "brief-chip-done-outline",
    "dropped": "brief-chip-dropped-outline",
}

_STATUS_OPTIONS: list[str] = list(_STATUS_CLASSES.keys())


def _status_class(status: str) -> str:
    # No `.get()` fallback — `_VALID_STATUSES` in core.briefs is the exhaustive
    # set, and the frontend never constructs status values independently. A
    # KeyError here surfaces schema drift (typo / new status not wired) at
    # render time instead of silently miscoloring the chip as `done`.
    return _STATUS_CLASSES[status]


def _status_outline_class(status: str) -> str:
    return _STATUS_OUTLINE_CLASSES[status]


def _relative_time(dt: datetime) -> str:
    """Compact relative time like '3d', '5h', '2m'. Falls back to 'now'."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = datetime.now(tz=timezone.utc) - dt
    s = int(delta.total_seconds())
    if s < 60:
        return "now"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


def _render_brief_row(brief: BriefRow) -> None:
    """Two-line list row: title + meta (status chip · refs · relative time)."""
    ui.label(brief.title).classes("brief-row-title text-weight-medium")
    with ui.row().classes("items-center gap-2 q-mt-xs"):
        # color=None suppresses NiceGUI's default color="primary" — otherwise
        # Quasar adds .bg-primary which !important-beats our state classes.
        ui.chip(brief.status, color=None).classes(
            f"brief-status-chip {_status_class(brief.status)}"
        ).props("dense")
        ui.label(
            f"{len(brief.content_ids)} ref{'s' if len(brief.content_ids) != 1 else ''}"
            f" · {_relative_time(brief.drafted_at)}"
        ).classes("text-caption text-grey")


def _field_label(text: str) -> None:
    """Caption-grey label above each form field — matches read-view convention."""
    ui.label(text).classes("text-caption text-grey q-mb-xs")


def _render_status_chip_menu(
    brief: BriefRow,
    *,
    on_status_change: Callable[[str], object],
) -> None:
    """Status chip in read-mode header; click opens a menu of status options.

    Selecting one calls `on_status_change(new_status)` — handler does the
    `data.update_brief(...)` call + refresh.

    `on_status_change` must be passed through to `menu_item.on_click`
    directly (not wrapped in `asyncio.create_task`) so NiceGUI awaits the
    coroutine inside its own slot context — otherwise `ui.notify` inside
    the handler raises "current slot cannot be determined".
    """
    chip = (
        ui.chip(brief.status, color=None)
        .classes(f"brief-status-chip cursor-pointer {_status_class(brief.status)}")
        .props("dense")
    )
    with chip:
        # anchor/self pair plus Quasar's built-in viewport-edge avoidance keep
        # the menu from clipping when the chip sits near the bottom of a
        # narrow viewport (mobile via Capacitor wrapper).
        with ui.menu().classes("brief-status-menu").props(
            "anchor='bottom left' self='top left'"
        ):
            for s in _STATUS_OPTIONS:
                ui.menu_item(
                    s,
                    on_click=lambda _e, _s=s: on_status_change(_s),
                ).classes(_status_class(s)).props("dense")


def _render_read_mode(
    brief: BriefRow,
    *,
    ref_urls: dict[str, str],
    on_enter_edit: Callable[[], None],
    on_status_change: Callable[[str], object],
) -> None:
    """Right pane in read-mode: header, question card, refs, action row, body.

    *ref_urls* maps each ref's content id to its corpus URL; a ref missing from
    it (not in the corpus) shows only its id chip."""
    ui.label(brief.title).classes("text-h5 q-mb-xs")

    with ui.row().classes("items-center gap-2 q-mb-md"):
        _render_status_chip_menu(brief, on_status_change=on_status_change)
        ui.label(
            brief.drafted_at.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
        ).classes("text-caption text-grey")

    with ui.card().classes("research-context-card q-pa-md q-mb-md w-full"):
        ui.markdown(brief.question)

    if brief.content_ids:
        with ui.row().classes("items-center gap-2 q-mb-sm"):
            ui.label("Refs:").classes("text-caption text-grey")
            for cid in brief.content_ids:
                if url := ref_urls.get(cid):
                    copy_chip(url, icon="link", what="URL")
                copy_chip(cid)

    if brief.opening_moves:
        ui.label("Opening moves:").classes("text-caption text-grey q-mt-sm")
        ui.markdown("\n".join(f"- {m}" for m in brief.opening_moves)).classes("q-mb-md")

    with ui.row().classes("items-center gap-2 q-mb-md"):

        async def _copy_body() -> None:
            await ui.run_javascript(
                f"navigator.clipboard.writeText({json.dumps(brief.body)})"
            )
            ui.notify("Brief body copied", type="positive")

        ui.button("Copy body", icon="content_copy", on_click=_copy_body).props(
            "unelevated color=accent"
        )
        ui.button("Edit", icon="edit", on_click=lambda _e: on_enter_edit()).props(
            "flat color=accent"
        )

    with ui.expansion("Full brief", icon="article").classes(
        "brief-body-expansion w-full"
    ):
        ui.markdown(brief.body)


def _render_edit_mode(
    brief: BriefRow,
    *,
    on_save: Callable[[dict], object],
    on_cancel: Callable[[], None],
) -> None:
    """Right pane in edit-mode: two sections (Identity / Desk context) +
    Save/Cancel row. Status renders as selectable chips (not ui.select).
    """
    edit_state: dict = {"status": brief.status}

    # ── Identity section ──
    _field_label("Title")
    title_input = ui.input(value=brief.title).classes("w-full q-mb-md").props("dense")

    _field_label("Status")
    status_row = ui.row().classes("gap-1 q-mb-md")

    @ui.refreshable
    def _status_chips() -> None:
        with status_row:
            for s in _STATUS_OPTIONS:
                active = s == edit_state["status"]
                cls = _status_class(s) if active else _status_outline_class(s)
                # color=None suppresses NiceGUI's default color="primary" —
                # otherwise Quasar adds .bg-primary / .text-primary which
                # !important-beats our oklch token classes.
                ui.button(
                    s, color=None, on_click=lambda _e, _s=s: _set_status(_s)
                ).classes(f"brief-status-chip {cls}").props(
                    "dense no-caps " + ("unelevated" if active else "outline")
                )

    def _set_status(s: str) -> None:
        edit_state["status"] = s
        status_row.clear()
        _status_chips()

    _status_chips()

    _field_label("Question")
    question_input = (
        ui.textarea(value=brief.question)
        .classes("w-full q-mb-md")
        .props("rows=3 dense")
    )

    _field_label("Opening moves (one per line; blank lines ignored)")
    opening_moves_text = "\n".join(brief.opening_moves or [])
    opening_input = (
        ui.textarea(value=opening_moves_text)
        .classes("w-full q-mb-md")
        .props("rows=4 dense")
    )

    ui.separator().classes("separator-subtle q-mb-md")

    # ── Desk context section ──
    _field_label("Body (markdown)")
    body_input = (
        ui.textarea(value=brief.body)
        .classes("w-full q-mb-md brief-body-editor")
        .props("autogrow dense input-style='font-family: monospace;'")
    )

    _field_label("Content IDs (comma-separated, e.g. c_3f2a1b, c_7d9c4e)")
    content_ids_input = (
        ui.input(value=", ".join(brief.content_ids))
        .classes("w-full q-mb-md")
        .props("dense")
    )

    # ── Save / Cancel row ──
    # q-mt-sm (not q-mt-md) — fields above already carry q-mb-md, so q-mt-md
    # here doubles the gap. Matches the Profile dialog save-row spacing.
    with ui.row().classes("items-center gap-2 q-mt-sm"):

        async def _on_save_click() -> None:
            patches: dict = {
                "title": title_input.value,
                "status": edit_state["status"],
                "question": question_input.value,
                "body": body_input.value,
                "content_ids": [
                    c.strip() for c in content_ids_input.value.split(",") if c.strip()
                ],
                "opening_moves": [
                    line.strip()
                    for line in opening_input.value.split("\n")
                    if line.strip()
                ]
                or None,
            }
            result = on_save(patches)
            if asyncio.iscoroutine(result):
                await result

        # color=primary matches every other Save commit in the app (Profile
        # dialog, Add Fact, etc.). Accent-blue Save here was a one-off.
        ui.button("Save", icon="save", on_click=_on_save_click).props(
            "unelevated color=primary"
        )
        ui.button("Cancel", icon="close", on_click=lambda _e: on_cancel()).props("flat")


def _render_brief_detail(
    brief: BriefRow,
    *,
    ref_urls: dict[str, str],
    state: dict,
    panel_reload: Callable[[], Awaitable[None]],
    panel_refetch_detail: Callable[[], Awaitable[None]],
    detail_refresh: Callable[[], None],
) -> None:
    """Dispatch read vs edit mode based on `state['editing']`."""

    def _enter_edit() -> None:
        state["editing"] = True
        detail_refresh()

    def _exit_edit() -> None:
        state["editing"] = False
        detail_refresh()

    async def _on_status_change(new_status: str) -> None:
        try:
            updated = await data.update_brief(brief.brief_id, status=new_status)
        except ValueError as e:
            ui.notify(f"Error: {e}", type="negative")
            return
        if updated is None:
            ui.notify("Brief not found", type="negative")
            return
        ui.notify(f"Status → {new_status}", type="positive")
        await panel_reload()
        await panel_refetch_detail()

    async def _on_save(patches: dict) -> None:
        try:
            updated = await data.update_brief(brief.brief_id, **patches)
        except ValueError as e:
            ui.notify(f"Error: {e}", type="negative")
            return
        if updated is None:
            ui.notify("Brief not found", type="negative")
            return
        ui.notify("Brief updated", type="positive")
        state["editing"] = False
        await panel_reload()
        await panel_refetch_detail()

    if state.get("editing"):
        _render_edit_mode(brief, on_save=_on_save, on_cancel=_exit_edit)
    else:
        _render_read_mode(
            brief,
            ref_urls=ref_urls,
            on_enter_edit=_enter_edit,
            on_status_change=_on_status_change,
        )


def build_briefs_panel() -> ListDetailPanel:
    """Briefs tab panel — generic ListDetailPanel + brief-specific renderers.

    `detail_state["editing"]` tracks read/edit mode for the currently-selected
    brief; ListDetailPanel.on_select resets it on row-change so a half-edited
    brief doesn't keep the next brief stuck in edit mode.
    """
    detail_state: dict = {"editing": False}
    panel_holder: dict = {}

    async def _fetch(brief_id: str) -> tuple[BriefRow, dict[str, str]] | None:
        brief = await data.read_brief(brief_id)
        if brief is None:
            return None
        return brief, await data.urls_for_content_ids(brief.content_ids)

    def _render(detail: tuple[BriefRow, dict[str, str]]) -> None:
        panel = panel_holder["panel"]
        b, ref_urls = detail
        _render_brief_detail(
            b,
            ref_urls=ref_urls,
            state=detail_state,
            panel_reload=panel.reload,
            panel_refetch_detail=panel.refetch_detail,
            detail_refresh=panel.refresh_detail,
        )

    panel = build_list_detail_panel(
        ListDetailConfig(
            title="Briefs",
            fetch_list=data.list_briefs,
            fetch_detail=_fetch,
            summary_key=lambda b: b.brief_id,
            render_row=_render_brief_row,
            render_detail=_render,
            filters=[
                FilterChip("All", lambda _b: True),
                FilterChip("Drafted", lambda b: b.status == "drafted"),
                FilterChip("Done", lambda b: b.status == "done"),
            ],
            page_size=15,
            load_more_step=10,
            empty_state_text=(
                "No briefs yet — they appear here after a voice reception session."
            ),
            empty_state_icon="notes",
        )
    )

    # Reset edit-mode whenever the user switches to a different brief.
    def _on_select_reset() -> None:
        detail_state["editing"] = False

    panel_holder["panel"] = panel
    panel.on_select = _on_select_reset
    return panel
