# src/frontend/notes_panel.py
# Notes tab — per-note browse of the voice notes, grouped under date
# headers. Detail pane carries a promote-to-wiki toggle button (NA-2)
# whose click drives a data-facade write + panel refresh; the flip is
# consumed downstream by knowledge-pipeline's promote_notes asset.

import asyncio
import logging

from collections.abc import Awaitable, Callable
from datetime import date

from core.notes import NoteRow
from nicegui import ui

from frontend import data
from frontend.list_detail_panel import (
    FilterChip,
    ListDetailConfig,
    ListDetailPanel,
    build_list_detail_panel,
)
from frontend.ui_helpers import MARKDOWN_EXTRAS

log = logging.getLogger(__name__)


def _date_group_label(d: date) -> str:
    """Date header for the list: 'Today' / 'Yesterday' / '17 Jun' (current-year)
    or '17 Jun 2025' (older), matching how the eye scans a temporal list."""
    today = date.today()
    delta = (today - d).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Yesterday"
    if d.year == today.year:
        return d.strftime("%-d %b")
    return d.strftime("%-d %b %Y")


def _render_note_row(note: NoteRow) -> None:
    """Two-line list row: title (with a small auto_awesome prefix when the
    note is promoted) + source badge + entity count. Date comes from the
    group header. The `.note-row-promoted-icon` class is a CSS `:has()`
    hook — the wrapping `.brief-row` gains a green left-border when this
    icon is present, so promoted state is scannable at a glance."""
    with ui.row().classes("items-center gap-1 no-wrap"):
        if note.promote:
            ui.icon("auto_awesome", size="0.9rem").classes(
                "text-secondary note-row-promoted-icon"
            )
        ui.label(note.title).classes("note-row-title text-weight-medium")
    with ui.row().classes("items-center gap-2 q-mt-xs"):
        ui.chip(note.source, color=None).classes(
            "brief-status-chip brief-ref-chip"
        ).props("dense outline")
        if note.entities:
            n = len(note.entities)
            ui.label(f"· {n} entit{'y' if n == 1 else 'ies'}").classes(
                "text-caption text-grey"
            )


async def _toggle_promote(
    row: NoteRow,
    *,
    refresh_detail: Callable[[], Awaitable[None]],
    reload_list: Callable[[], Awaitable[None]],
    notify: Callable[..., object],
) -> None:
    """Flip a note's promote flag from the notes-tab detail pane.

    On success: writes the new bool via the data facade, refreshes the
    detail pane, reloads the list (so the `Promoted` FilterChip
    re-evaluates), and fires a toast. Un-promote's toast carries a 6s
    Undo action; promote's toast is bare-positive.

    On file-missing (rare — the note vanished between render and click):
    negative toast, no refresh, no crash.
    """
    new_val = not row.promote
    updated = await data.set_note_promote(row.note_id, new_val)
    if updated is None:
        notify("Note not found — try reloading", type="negative")
        return

    await refresh_detail()
    await reload_list()

    if new_val:
        notify("Promoted to wiki", type="positive")
    else:

        def _undo() -> None:
            asyncio.create_task(
                _toggle_promote(
                    updated,
                    refresh_detail=refresh_detail,
                    reload_list=reload_list,
                    notify=notify,
                )
            )

        notify(
            "Un-promoted",
            type="warning",
            timeout=6000,
            actions=[{"label": "Undo", "handler": _undo}],
        )


_ENTITY_CHIP_CAP = 5


def _is_real_url(url: str) -> bool:
    """False for empty urls and RFC 2606 reserved TLDs (`.example`,
    `.test`, `.invalid`, `.localhost`) — these never resolve. kp_queue-
    sourced notes historically carry `https://knowledge-queue.example/…`
    placeholder urls that would render a broken "Open source" link.
    """
    if not url:
        return False
    lowered = url.lower()
    for tld in (".example", ".test", ".invalid", ".localhost"):
        if f"{tld}/" in lowered or lowered.endswith(tld):
            return False
    return True


def _render_note_detail(
    note: NoteRow,
    *,
    refresh_detail: Callable[[], Awaitable[None]],
    reload_list: Callable[[], Awaitable[None]],
) -> None:
    """Right pane, header order: title → single metadata row (source chip
    + date on the left, promote button on the right) → optional
    entities-hint row → optional source link → body.

    Single justify-between header row keeps the metadata + primary action
    on one horizontal band; a separate action row leaves an awkward
    vertical strip on the left of the promote button. Entity chips are
    capped at `_ENTITY_CHIP_CAP` with a `+N` overflow label so long
    entity lists don't wrap into a third visual row.
    """
    ui.label(note.title).classes("text-h5 q-mb-xs")
    with ui.row().classes("items-center justify-between q-mb-md w-full no-wrap"):
        with ui.row().classes("items-center gap-2"):
            ui.chip(note.source, color=None).classes(
                "brief-status-chip brief-ref-chip"
            ).props("dense outline")
            ui.label(note.date.strftime("%d %b %Y")).classes("text-caption text-grey")
        _render_promote_button(
            note, refresh_detail=refresh_detail, reload_list=reload_list
        )
    if note.entities:
        with ui.row().classes("items-center gap-1 q-mb-sm flex-wrap"):
            ui.label("About:").classes("text-caption text-grey")
            visible = note.entities[:_ENTITY_CHIP_CAP]
            overflow = len(note.entities) - len(visible)
            for e in visible:
                ui.chip(e, color=None).classes(
                    "brief-status-chip brief-ref-chip"
                ).props("dense outline")
            if overflow > 0:
                ui.label(f"+{overflow}").classes("text-caption text-grey")
    if _is_real_url(note.url):
        ui.link("Open source", note.url, new_tab=True).classes("q-mb-sm")
    ui.markdown(note.body, extras=MARKDOWN_EXTRAS).classes("w-full").style(
        "overflow-wrap:break-word; word-break:break-word; min-width:0"
    )


def _render_promote_button(
    note: NoteRow,
    *,
    refresh_detail: Callable[[], Awaitable[None]],
    reload_list: Callable[[], Awaitable[None]],
) -> None:
    label = "Promoted" if note.promote else "Promote to wiki"
    state_class = "note-promoted" if note.promote else "note-not-promoted"

    async def _click() -> None:
        await _toggle_promote(
            note,
            refresh_detail=refresh_detail,
            reload_list=reload_list,
            notify=ui.notify,
        )

    btn = ui.button(label, icon="auto_awesome", on_click=_click).classes(
        f"brief-status-chip {state_class}"
    )
    if note.promote:
        btn.props("unelevated dense")
    else:
        btn.props("outline dense")


def build_notes_panel() -> ListDetailPanel:
    """Notes tab panel — generic ListDetailPanel + note-specific renderers."""
    panel_holder: dict = {}

    def _render(note: NoteRow) -> None:
        panel = panel_holder["panel"]
        _render_note_detail(
            note,
            refresh_detail=panel.refresh_detail,
            reload_list=panel.reload,
        )

    panel = build_list_detail_panel(
        ListDetailConfig(
            title="Notes",
            fetch_list=data.list_notes,
            fetch_detail=data.read_note,
            summary_key=lambda n: n.note_id,
            render_row=_render_note_row,
            render_detail=_render,
            group_by=lambda n: _date_group_label(n.date),
            filters=[
                FilterChip("All", lambda _n: True),
                FilterChip("Promoted", lambda n: n.promote),
            ],
            page_size=15,
            load_more_step=10,
            empty_state_text=(
                "No notes yet — they appear here after you save one in a voice session."
            ),
            empty_state_icon="notes",
        )
    )
    panel_holder["panel"] = panel
    return panel
