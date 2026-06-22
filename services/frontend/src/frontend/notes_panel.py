# src/frontend/notes_panel.py
# Notes tab — per-note browse of the daily voice-captured notes. Read-only
# (capture happens via the voice agent's save_note; garble cleanup via the
# update_note_content MCP tool). Reuses the generic ListDetailPanel; rows are
# grouped under date headers (Today / Yesterday / "17 Jun") for scanability.

import logging

from datetime import date

from core.notes import NoteRow
from nicegui import ui

from frontend import data
from frontend.list_detail_panel import (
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
    """Two-line list row: title + source badge (date comes from the group header)."""
    ui.label(note.title).classes("note-row-title text-weight-medium")
    with ui.row().classes("items-center gap-2 q-mt-xs"):
        # Quiet metadata badge — same border-only treatment as brief ref chips,
        # backed by --clr-muted-foreground (no hardcoded color).
        ui.chip(note.source, color=None).classes(
            "brief-status-chip brief-ref-chip"
        ).props("dense outline")


def _render_note_detail(note: NoteRow) -> None:
    """Right pane: title, source + date caption, optional source link, body."""
    ui.label(note.title).classes("text-h5 q-mb-xs")
    with ui.row().classes("items-center gap-2 q-mb-md"):
        ui.chip(note.source, color=None).classes(
            "brief-status-chip brief-ref-chip"
        ).props("dense outline")
        ui.label(note.date.strftime("%d %b %Y")).classes("text-caption text-grey")
    if note.url:
        ui.link("Open source", note.url, new_tab=True).classes("q-mb-sm")
    ui.markdown(note.body, extras=MARKDOWN_EXTRAS).classes("w-full").style(
        "overflow-wrap:break-word; word-break:break-word; min-width:0"
    )


def build_notes_panel() -> ListDetailPanel:
    """Notes tab panel — generic ListDetailPanel + note-specific renderers."""
    return build_list_detail_panel(
        ListDetailConfig(
            title="Notes",
            fetch_list=data.list_notes,
            fetch_detail=data.read_note,
            summary_key=lambda n: n.note_id,
            render_row=_render_note_row,
            render_detail=_render_note_detail,
            group_by=lambda n: _date_group_label(n.date),
            page_size=15,
            load_more_step=10,
            empty_state_text=(
                "No notes yet — they appear here after you save one in a voice session."
            ),
            empty_state_icon="notes",
        )
    )
