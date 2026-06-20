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

log = logging.getLogger(__name__)

# Map brief status → Quasar chip color. Three states (past-participle tense):
# drafted = agent wrote it, awaiting user (positive/green); done = user
# finished it (grey-6); dropped = user won't pursue it (grey-7).
# Doom-64 negative (vivid orange) reserved for actual errors, not stale
# briefs.
_STATUS_COLORS: dict[str, str] = {
    "drafted": "positive",
    "done": "grey-6",
    "dropped": "grey-7",
}

_STATUS_OPTIONS: list[str] = list(_STATUS_COLORS.keys())


def _status_color(status: str) -> str:
    return _STATUS_COLORS.get(status, "grey-6")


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
        ui.chip(brief.status, color=_status_color(brief.status)).classes(
            "brief-status-chip"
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
    """Status chip in read-mode header; click opens a small menu of 5 options.

    Selecting one calls `on_status_change(new_status)` — handler does the
    `data.update_brief(...)` call + refresh.

    `on_status_change` must be passed through to `menu_item.on_click`
    directly (not wrapped in `asyncio.create_task`) so NiceGUI awaits the
    coroutine inside its own slot context — otherwise `ui.notify` inside
    the handler raises "current slot cannot be determined".
    """
    chip = (
        ui.chip(brief.status, color=_status_color(brief.status))
        .classes("brief-status-chip cursor-pointer")
        .props("dense")
    )
    with chip:
        with ui.menu():
            for s in _STATUS_OPTIONS:
                ui.menu_item(
                    s,
                    on_click=lambda _e, _s=s: on_status_change(_s),
                ).props(f"dense color={_status_color(s)}")


def _render_read_mode(
    brief: BriefRow,
    *,
    on_open_in_research: Callable[[BriefRow], None],
    on_enter_edit: Callable[[], None],
    on_status_change: Callable[[str], object],
) -> None:
    """Right pane in read-mode: header, question card, refs, action row, body."""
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
                ui.chip(cid, icon="article").classes("brief-status-chip").props(
                    "dense outline color=accent"
                )

    if brief.target_path:
        ui.label(f"Target: {brief.target_path}").classes(
            "text-caption font-mono q-mb-sm"
        )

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
        ui.button(
            "Open in Research",
            icon="science",
            on_click=lambda _e: on_open_in_research(brief),
        ).props("flat color=accent")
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
    Save/Cancel row. Status renders as 5 selectable chips (not ui.select).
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
                ui.button(s, on_click=lambda _e, _s=s: _set_status(_s)).classes(
                    "brief-status-chip"
                ).props(
                    "dense no-caps "
                    + (
                        f"unelevated color={_status_color(s)}"
                        if active
                        else f"outline color={_status_color(s)}"
                    )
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

    _field_label("Target path (optional)")
    target_path_input = (
        ui.input(value=brief.target_path or "").classes("w-full q-mb-md").props("dense")
    )

    # ── Save / Cancel row ──
    with ui.row().classes("items-center gap-2 q-mt-md"):

        async def _on_save_click() -> None:
            patches: dict = {
                "title": title_input.value,
                "status": edit_state["status"],
                "question": question_input.value,
                "body": body_input.value,
                "content_ids": [
                    c.strip() for c in content_ids_input.value.split(",") if c.strip()
                ],
                "target_path": target_path_input.value.strip() or None,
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

        ui.button("Save", icon="save", on_click=_on_save_click).props(
            "unelevated color=accent"
        )
        ui.button("Cancel", icon="close", on_click=lambda _e: on_cancel()).props("flat")


def _render_brief_detail(
    brief: BriefRow,
    *,
    state: dict,
    on_open_in_research: Callable[[BriefRow], None],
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
            on_open_in_research=on_open_in_research,
            on_enter_edit=_enter_edit,
            on_status_change=_on_status_change,
        )


def build_briefs_panel(
    *, on_open_in_research: Callable[[BriefRow], None]
) -> ListDetailPanel:
    """Briefs tab panel — generic ListDetailPanel + brief-specific renderers.

    `detail_state["editing"]` tracks read/edit mode for the currently-selected
    brief; ListDetailPanel.on_select resets it on row-change so a half-edited
    brief doesn't keep the next brief stuck in edit mode.
    """
    detail_state: dict = {"editing": False}
    panel_holder: dict = {}

    def _render(b: BriefRow) -> None:
        panel = panel_holder["panel"]
        _render_brief_detail(
            b,
            state=detail_state,
            on_open_in_research=on_open_in_research,
            panel_reload=panel.reload,
            panel_refetch_detail=panel.refetch_detail,
            detail_refresh=panel.refresh_detail,
        )

    panel = build_list_detail_panel(
        ListDetailConfig(
            title="Briefs",
            fetch_list=data.list_briefs,
            fetch_detail=data.read_brief,
            summary_key=lambda b: b.brief_id,
            render_row=_render_brief_row,
            render_detail=_render,
            filters=[
                FilterChip("All", lambda _b: True),
                FilterChip("Drafted", lambda b: b.status == "drafted"),
                FilterChip("Done", lambda b: b.status == "done"),
            ],
            empty_state_text=(
                "No briefs yet — they appear here after a voice reception session."
            ),
        )
    )

    # Reset edit-mode whenever the user switches to a different brief.
    def _on_select_reset() -> None:
        detail_state["editing"] = False

    panel_holder["panel"] = panel
    panel.on_select = _on_select_reset
    return panel
