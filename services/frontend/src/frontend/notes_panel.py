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
from frontend.promote_dialog import open_promote_dialog
from frontend.ui_helpers import MARKDOWN_EXTRAS, meta_row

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
    """List row: title (+ auto_awesome prefix when promoted) / source + entity
    count. `.note-row-promoted-icon` is a `:has()` hook — parent card gains a
    green left-border when the icon is present."""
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
    positive_message: str = "Promoted to wiki",
) -> None:
    """Flip promote flag; on file-missing, negative toast + no refresh."""
    new_val = not row.promote
    updated = await data.set_note_promote(row.note_id, new_val)
    if updated is None:
        notify("Note not found — try reloading", type="negative")
        return

    # Notify BEFORE refresh — refresh tears down the click's slot; ui.notify
    # then can't resolve its parent.
    if new_val:
        notify(positive_message, type="positive")
    else:
        notify(
            "Un-promoted — click 'Promote to wiki' to restore",
            type="warning",
            timeout=6000,
        )

    await refresh_detail()
    await reload_list()


async def _on_promote_click(
    row: NoteRow,
    *,
    refresh_detail: Callable[[], Awaitable[None]],
    reload_list: Callable[[], Awaitable[None]],
    notify: Callable[..., object],
    open_dialog: Callable[..., Awaitable[None]] = open_promote_dialog,
) -> None:
    """Un-promote / zero-hint → direct flip. Forward + hints → canonicalize dialog."""
    if row.promote:
        await _toggle_promote(
            row,
            refresh_detail=refresh_detail,
            reload_list=reload_list,
            notify=notify,
        )
        return
    if not row.entities:
        await _toggle_promote(
            row,
            refresh_detail=refresh_detail,
            reload_list=reload_list,
            notify=notify,
            positive_message="Promoted to wiki (no entities tagged)",
        )
        return
    await open_dialog(
        row,
        refresh_detail=refresh_detail,
        reload_list=reload_list,
        notify=notify,
    )


_ENTITY_CHIP_CAP = 5


def _render_note_detail(
    note: NoteRow,
    *,
    content_id: str | None = None,
    refresh_detail: Callable[[], Awaitable[None]],
    reload_list: Callable[[], Awaitable[None]],
) -> None:
    """Detail pane: title / metadata + promote button (justify-between) /
    entities / copyable URL + content-id rows and source link / body.

    *content_id* is the corpus id the note's URL resolves to; notes do not
    store one, so it is ``None`` when the URL is not in the corpus."""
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
    if note.url or content_id:
        with ui.column().classes("w-full gap-1 q-mb-md"):
            if note.url:
                meta_row("URL", note.url)
            if content_id:
                meta_row("ID", content_id, mono=True, what="Content ID")
            if note.url:
                ui.link("Open source", note.url, new_tab=True).classes("text-caption")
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
        await _on_promote_click(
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

    async def _fetch(note_id: str) -> tuple[NoteRow, str | None] | None:
        note = await data.read_note(note_id)
        if note is None:
            return None
        return note, await data.content_id_for_url(note.url) if note.url else None

    def _render(detail: tuple[NoteRow, str | None]) -> None:
        panel = panel_holder["panel"]
        note, content_id = detail
        # refetch_detail re-reads from disk; plain refresh_detail would
        # repaint the cached NoteRow so the promote button never flips.
        _render_note_detail(
            note,
            content_id=content_id,
            refresh_detail=panel.refetch_detail,
            reload_list=panel.reload,
        )

    panel = build_list_detail_panel(
        ListDetailConfig(
            title="Notes",
            fetch_list=data.list_notes,
            fetch_detail=_fetch,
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
