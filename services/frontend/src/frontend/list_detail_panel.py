# src/frontend/list_detail_panel.py
# Generic 2-pane list-detail layout.
#
# Briefs uses it first. Notes / articles can migrate to this abstraction
# in a follow-up PR without re-touching the panel internals — they
# just supply a `ListDetailConfig` with their own renderers.

import asyncio
import logging

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from nicegui import ui

log = logging.getLogger(__name__)

Summary = TypeVar("Summary")
Detail = TypeVar("Detail")


@dataclass
class FilterChip:
    label: str
    predicate: Callable[[Any], bool]


@dataclass
class ListDetailConfig(Generic[Summary, Detail]):
    title: str
    fetch_list: Callable[[], Awaitable[list[Summary]]]
    fetch_detail: Callable[[str], Awaitable[Detail | None]]
    summary_key: Callable[[Summary], str]
    render_row: Callable[[Summary], None]
    render_detail: Callable[[Detail], None]
    filters: list[FilterChip] = field(default_factory=list)
    # When set, a caption divider is emitted whenever the group key changes as
    # the (already-ordered) list is walked — e.g. date headers for notes.
    group_by: Callable[[Summary], str] | None = None
    # When set, only the first `page_size` filtered rows render; a "Load more"
    # button reveals the next `load_more_step` (defaults to `page_size`). None
    # renders the whole list.
    page_size: int | None = None
    load_more_step: int | None = None
    empty_state_text: str = "Nothing yet."
    empty_state_icon: str = "inbox"


@dataclass
class ListDetailPanel:
    """Returned handle.

    `reload()` re-fetches the list (e.g. on tab focus).
    `refresh_detail()` re-renders the right pane without re-fetching the list
    or the detail object — used when caller mutates its own per-detail state
    (e.g. toggling read/edit mode) and needs the pane to redraw.
    `on_select` is fired (when set) right after the user selects a new row;
    callers use it to reset per-detail state like edit-mode flags.
    """

    root: ui.element
    reload: Callable[[], Awaitable[None]]
    refresh_detail: Callable[..., Any]
    refetch_detail: Callable[[], Awaitable[None]]
    on_select: Callable[[], None] | None = None


def build_list_detail_panel(config: ListDetailConfig) -> ListDetailPanel:
    """Build a 2-pane layout: filter chips + scrollable list left, detail right.

    Behaviour:
      - Empty state shown when list is empty or filter excludes all rows.
      - Clicking a row fetches its detail and rebuilds the right pane.
      - Filter chips run pure-function `predicate` against cached items —
        no re-fetch on filter change.
      - Mobile (<= 768px) is a drill-down, not a split: the list pane owns the
        whole page until a row is selected, then the detail pane replaces it and
        a "Back" button returns. Driven by the `detail-open` class this function
        toggles on the splitter root, read by the `.briefs-splitter` media-query
        rules in styles.css.
    """
    state: dict[str, Any] = {
        "items": [],
        "selected_id": None,
        "detail": None,
        "filter_idx": 0,
        "shown": config.page_size,  # None = render all
    }

    def _filtered_items() -> list[Summary]:
        items = state["items"]
        if config.filters:
            pred = config.filters[state["filter_idx"]].predicate
            items = [i for i in items if pred(i)]
        return items

    @ui.refreshable
    def list_view() -> None:
        items: list[Any] = _filtered_items()
        if not items:
            # Icon + label stack — matches session sidebar / research sidebar
            # empty-state idiom instead of a bare text label.
            with ui.column().classes("w-full items-center q-py-md gap-1"):
                ui.icon(config.empty_state_icon, size="2rem").classes("text-grey")
                ui.label(config.empty_state_text).classes(
                    "text-caption text-grey text-center"
                )
            return
        shown = state["shown"]
        visible = items[:shown] if shown is not None else items
        current_group: str | None = None
        for item in visible:
            if config.group_by is not None:
                group = config.group_by(item)
                if group != current_group:
                    current_group = group
                    # Divider, not a row — sits outside the clickable card.
                    ui.label(group).classes(
                        "text-caption text-grey q-mt-sm q-mb-xs list-group-label"
                    )
            item_id = config.summary_key(item)
            row = (
                ui.card()
                .tight()
                .classes("cursor-pointer brief-row q-pa-sm q-mb-xs w-full")
            )
            with row:
                config.render_row(item)
            row.on("click", lambda _e, _id=item_id: asyncio.create_task(_select(_id)))

        remaining = len(items) - len(visible)
        if remaining > 0:
            ui.button(
                f"Load more ({remaining})",
                icon="expand_more",
                on_click=_load_more,
            ).props("flat dense no-caps color=accent").classes("w-full q-mt-sm")

    def _load_more() -> None:
        step = config.load_more_step or config.page_size
        if state["shown"] is not None and step:
            state["shown"] += step
        list_view.refresh()

    @ui.refreshable
    def detail_view() -> None:
        if state["selected_id"] is None:
            ui.label("Select an item to view details").classes(
                "text-grey q-pa-md text-caption"
            )
            return
        # Only visible under the mobile media query, where the two panes are a
        # drill-down rather than a side-by-side split.
        ui.button("Back", icon="arrow_back", on_click=_back).props(
            "flat dense no-caps color=accent"
        ).classes("list-detail-back q-mb-sm")
        detail = state["detail"]
        if detail is None:
            ui.label("Item not found").classes("text-grey q-pa-md")
            return
        config.render_detail(detail)

    async def _select(item_id: str) -> None:
        state["selected_id"] = item_id
        state["detail"] = await config.fetch_detail(item_id)
        if panel.on_select is not None:
            panel.on_select()
        splitter.classes(add="detail-open")
        detail_view.refresh()

    def _back() -> None:
        """Mobile drill-down: return to the list pane, dropping the selection."""
        state["selected_id"] = None
        state["detail"] = None
        splitter.classes(remove="detail-open")
        detail_view.refresh()

    @ui.refreshable
    def filters_view() -> None:
        if not config.filters:
            return
        with ui.row().classes("gap-1 q-mb-sm"):
            for i, fc in enumerate(config.filters):
                active = i == state["filter_idx"]
                cls = "brief-filter-chip" + (" brief-filter-active" if active else "")
                ui.button(fc.label, on_click=lambda _e, _i=i: _set_filter(_i)).classes(
                    cls
                ).props(
                    "dense no-caps "
                    + ("unelevated color=accent" if active else "outline color=accent")
                )

    def _set_filter(idx: int) -> None:
        state["filter_idx"] = idx
        state["shown"] = config.page_size  # collapse back to first page
        filters_view.refresh()
        list_view.refresh()

    async def refetch_detail() -> None:
        """Re-fetch the currently-selected detail from `config.fetch_detail`
        and refresh the right pane. Used after a save that mutated the
        underlying record so the read-mode view shows the new state.
        """
        if state["selected_id"] is None:
            return
        state["detail"] = await config.fetch_detail(state["selected_id"])
        detail_view.refresh()

    async def reload() -> None:
        try:
            state["items"] = await config.fetch_list()
        except Exception:
            log.exception("ListDetailPanel(%s) reload failed", config.title)
            state["items"] = []
        list_view.refresh()
        # If the previously-selected item is no longer in the list, clear detail.
        if state["selected_id"] is not None:
            keys = {config.summary_key(i) for i in state["items"]}
            if state["selected_id"] not in keys:
                _back()

    # limits are percentages (matches the default unit of `value`). 20% ≈ 220px
    # on a 1024px laptop — designer's lower-bound recommendation. Upper 70%
    # keeps the detail pane usable when user drags the splitter wide.
    splitter = (
        ui.splitter(value=35, limits=(20.0, 70.0))
        .classes("w-full h-full briefs-splitter")
        .props("before-class=overflow-auto after-class=overflow-auto")
    )
    with splitter.before:
        with ui.column().classes("w-full gap-2 q-pa-md"):
            filters_view()
            list_view()
    with splitter.after:
        with ui.column().classes("w-full q-pa-md"):
            detail_view()

    panel = ListDetailPanel(
        root=splitter,
        reload=reload,
        refresh_detail=detail_view.refresh,
        refetch_detail=refetch_detail,
    )
    return panel
