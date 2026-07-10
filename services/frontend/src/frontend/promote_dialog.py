# src/frontend/promote_dialog.py
#
# Promote-canonicalize dialog for the notes tab.
#
# On promote-click the user is shown, per hint, whether it resolves ✓ to an
# existing kp wiki entity (via resolve.json) or would ⚠ mint a new one. For
# ⚠ hints, a slim asynchronous vector search over kp's `wiki` collection
# surfaces up to N canonical suggestions the user can swap-to. On confirm
# the chosen list is written to the note's `entities` frontmatter and only
# then is `promote` flipped true.
#
# Two conflict rules keep the surface honest:
#   • resolve-side wins over vector — a ✓ hint never renders suggestions.
#   • normalize-match auto-promote — a ⚠ hint whose top vector suggestion
#     shares the same normalized text is silently upgraded to ✓ with that
#     canonical, avoiding a self-contradicting swap chip.
#
# Pure state (build_row_states, mutations, chosen_entities) is decoupled
# from the NiceGUI widget so behaviour can be tested at disk / list-level.

import asyncio
import logging

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from core.notes import NoteRow
from nicegui import background_tasks, ui

from frontend import data

log = logging.getLogger(__name__)


Status = Literal["resolved", "mint"]


@dataclass
class PromoteRowState:
    """One hint row inside the dialog.

    Semantics of the fields at confirm-time:
      • `removed=True` — user clicked ✕; excluded from `chosen_entities`.
      • `canonical` — what actually gets written; starts as `hint` (or the
        resolve.json canonical name on ✓), mutates on chip-swap.
      • `entity_id` — the kp entity the row binds to (set on ✓ or on swap).
    """

    hint: str
    status: Status  # ✓ resolved / ⚠ would mint
    canonical: str
    entity_id: str | None = None
    removed: bool = False
    suggestions: list[tuple[str, str]] = field(default_factory=list)
    suggestions_loaded: bool = False


def build_row_states(
    hints: list[str], resolve_index: dict[str, str]
) -> list[PromoteRowState]:
    """One row per hint. Rows starts ✓ when the hint's normalized form is a
    key in `resolve_index` (canonical name replaces the raw hint); ⚠
    otherwise. Suggestion lists start empty and load asynchronously."""
    out: list[PromoteRowState] = []
    for hint in hints:
        key = data.normalize_name(hint)
        canonical_hit = resolve_index.get(key)
        if canonical_hit is not None:
            out.append(
                PromoteRowState(
                    hint=hint,
                    status="resolved",
                    canonical=canonical_hit,
                    entity_id=None,  # resolve.json alias→name only; id lookup would be a hop we don't need for the write
                )
            )
        else:
            out.append(
                PromoteRowState(
                    hint=hint,
                    status="mint",
                    canonical=hint,
                )
            )
    return out


def swap_to(row: PromoteRowState, canonical: str, entity_id: str) -> None:
    """User tapped a suggestion chip — bind row to that canonical."""
    row.canonical = canonical
    row.entity_id = entity_id
    row.status = "resolved"


def add_free_text_row(rows: list[PromoteRowState], name: str) -> None:
    """Prepend a user-typed entity as a rendered ⚠ (deliberate-mint) row.

    User-added is the highest-salience link (they typed it just now), so
    it lands at the top of the list, ahead of the agent's suggested hints.
    Marked `suggestions_loaded=True` so `hydrate_rows` skips it — surfacing
    swap-chips under text the user just typed is noise. Same ✕ / remove
    path as hint rows so a wrongly-added entry is fixable.
    """
    rows.insert(
        0,
        PromoteRowState(
            hint=name,
            status="mint",
            canonical=name,
            suggestions_loaded=True,
        ),
    )


def apply_suggestions(row: PromoteRowState, hits: list[tuple[str, str]]) -> None:
    """Attach async-loaded suggestions to a ⚠ row.

    Inverse conflict rule: if the top hit's normalized title equals the
    hint's normalized text, auto-promote the row (silent bind) — the swap
    chip would otherwise point at the same name the row already carries.
    """
    row.suggestions = hits
    row.suggestions_loaded = True
    if row.status == "mint" and hits:
        top_title, top_eid = hits[0]
        if data.normalize_name(top_title) == data.normalize_name(row.hint):
            swap_to(row, top_title, top_eid)


def should_show_chips(row: PromoteRowState) -> bool:
    """Conflict rule (§5.2): only ⚠ rows surface swap chips. A ✓ row's
    binding is authoritative — vector suggestions never override it."""
    return row.status == "mint" and row.suggestions_loaded and bool(row.suggestions)


def chosen_entities(rows: list[PromoteRowState]) -> list[str]:
    """Order-preserving list of every non-removed row's canonical name.

    Free-text additions live in the same list (see `add_free_text_row`) so
    ordering is stable and every entry gets the same render + remove path.
    Dedup + 5-cap deferred to core.notes.set_note_entities (single home).
    """
    return [r.canonical for r in rows if not r.removed]


async def _finalise_promote(
    note_id: str, chosen: list[str]
) -> tuple[NoteRow | None, NoteRow | None]:
    """Write entities then flip promote. Returns (entities_row, promote_row);
    (None, None) when the note file has vanished between render and confirm."""
    entities_row = await data.set_note_entities(note_id, chosen)
    if entities_row is None:
        return None, None
    promote_row = await data.set_note_promote(note_id, True)
    return entities_row, promote_row


async def hydrate_rows(
    rows: list[PromoteRowState],
    *,
    refresh_hook: Callable[[], object] | None = None,
    is_active: Callable[[], bool] = lambda: True,
) -> None:
    """Fan out per-hint wiki-suggestion queries for every ⚠ row in parallel.

    Per-hint search failure is isolated: one row raising leaves the others'
    suggestions intact (the plan's default-safe contract at §7). The
    `refresh_hook` is called after each row's suggestions land IFF
    `is_active()` — protects the widget's `ui.refreshable` slot from a
    refresh-after-teardown race when the user cancels or confirms while
    hydration is still in flight.
    """

    async def _one(row: PromoteRowState) -> None:
        try:
            hits = await data.wiki_suggestions_for_hint(row.hint, n=3)
        except Exception:  # noqa: BLE001 — per-row isolation, plan §5.2
            hits = []
        apply_suggestions(row, hits)
        if refresh_hook is not None and is_active():
            refresh_hook()

    await asyncio.gather(
        *(
            _one(row)
            for row in rows
            if row.status == "mint" and not row.suggestions_loaded
        ),
        return_exceptions=True,
    )


# ── NiceGUI widget ───────────────────────────────────────────────────────────


async def open_promote_dialog(
    note: NoteRow,
    *,
    refresh_detail: Callable[[], Awaitable[None]],
    reload_list: Callable[[], Awaitable[None]],
    notify: Callable[..., object] = ui.notify,
) -> None:
    """Open the confirmation dialog. Hints resolve ✓/⚠ synchronously against
    resolve.json; ⚠ rows hydrate their suggestion chips asynchronously so
    the click-path doesn't block on remote Chroma calls."""
    resolve_index = data.resolve_name_index()
    rows = build_row_states(list(note.entities), resolve_index)
    active = {"open": True}
    hydrate_task: dict[str, asyncio.Task | None] = {"t": None}

    def _deactivate() -> None:
        active["open"] = False
        t = hydrate_task["t"]
        if t is not None and not t.done():
            t.cancel()

    dialog = ui.dialog()
    dialog.on("hide", _deactivate)
    with dialog, ui.card().classes("content-card").style(
        "max-width: min(560px, 92vw); width: 100%"
    ):
        ui.label(f'Promote "{note.title}"').classes("text-subtitle1")
        ui.label("This note will attach to these wiki entities:").classes(
            "text-caption text-grey q-mb-none"
        )
        ui.label(
            "Status uses the current wiki snapshot; suggestions may differ."
        ).classes("text-caption text-grey q-mb-sm")

        rows_container = ui.column().classes("w-full gap-2")

        @ui.refreshable
        def _render_rows() -> None:
            with rows_container:
                rows_container.clear()
                for idx, row in enumerate(rows):
                    if row.removed:
                        continue
                    _render_row(row, idx)

        def _render_row(row: PromoteRowState, idx: int) -> None:
            with ui.row().classes("items-center gap-2 w-full no-wrap").style(
                "min-height: 34px"
            ):
                if row.status == "resolved":
                    ui.icon("check_circle", size="1.1rem").style(
                        "color: var(--clr-secondary)"
                    )
                else:
                    ui.icon("warning", size="1.1rem").style("color: var(--clr-chart-5)")
                ui.label(row.canonical).classes("text-body2")
                if should_show_chips(row):
                    with ui.row().classes("items-center gap-1 flex-wrap"):
                        for title, eid in row.suggestions:
                            _swap_chip(row, title, eid)
                elif row.status == "mint" and not row.suggestions_loaded:
                    ui.label("⋯ loading suggestions").classes(
                        "text-caption text-grey"
                    ).style("font-style: italic; opacity: 0.6")
                ui.space()
                ui.button(icon="close", on_click=lambda r=row: _remove(r)).props(
                    "flat dense round"
                )

        def _swap_chip(row: PromoteRowState, title: str, eid: str) -> None:
            def _on_click() -> None:
                swap_to(row, title, eid)
                _render_rows.refresh()

            ui.chip(title, icon="link", on_click=_on_click).classes(
                "brief-status-chip"
            ).style("background: var(--clr-accent); color: white").props("dense")

        def _remove(row: PromoteRowState) -> None:
            row.removed = True
            _render_rows.refresh()

        _render_rows()

        # free-text add row
        add_input = ui.input(placeholder="Add entity…").props("dense outlined")

        def _add_entity() -> None:
            v = (add_input.value or "").strip()
            if not v:
                return
            add_free_text_row(rows, v)
            add_input.set_value("")
            _render_rows.refresh()

        ui.button("Add", on_click=_add_entity).props("flat dense")

        async def _confirm() -> None:
            dialog.close()
            chosen = chosen_entities(rows)
            entities_row, promote_row = await _finalise_promote(note.note_id, chosen)
            if promote_row is None:
                notify("Note not found — try reloading", type="negative")
                return
            notify("Promoted to wiki", type="positive")
            await refresh_detail()
            await reload_list()

        with ui.row().classes("q-mt-sm justify-end gap-2 w-full"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            ui.button("Promote", on_click=_confirm).props("unelevated")

    dialog.open()

    hydrate_task["t"] = background_tasks.create(
        hydrate_rows(
            rows,
            refresh_hook=_render_rows.refresh,
            is_active=lambda: active["open"],
        )
    )
