# src/frontend/briefs_panel.py
# Briefs tab — list of YAML-frontmatter briefs the voice agent wrote
# during reception turns + a detail view with the exit-ramp UX hooks
# (Copy body to clipboard + Open in Research panel).

import json
import logging

from collections.abc import Callable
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

# Map brief status → Quasar chip color. Doom-64 negative is vivid orange =
# urgency, so abandoned/superseded use grey-7 (stale, not broken). Reserve
# negative for actual errors.
_STATUS_COLORS: dict[str, str] = {
    "published": "positive",
    "claimed": "warning",
    "executed": "grey-6",
    "abandoned": "grey-7",
    "superseded": "grey-7",
}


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


def _render_brief_detail(
    brief: BriefRow,
    *,
    on_open_in_research: Callable[[BriefRow], None],
) -> None:
    """Right pane: title, status, accent-bordered question, refs, action row,
    collapsed body."""
    ui.label(brief.title).classes("text-h5 q-mb-xs")

    with ui.row().classes("items-center gap-2 q-mb-md"):
        ui.chip(brief.status, color=_status_color(brief.status)).classes(
            "brief-status-chip"
        ).props("dense")
        ui.label(
            brief.drafted_at.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
        ).classes("text-caption text-grey")

    # Question — accent-bordered card reusing the research-context-card token.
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

    # Action row — Copy body is the primary (load-bearing exit-ramp hook).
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

    # Collapsed body — keeps actions above the fold.
    with ui.expansion("Full brief", icon="article").classes(
        "brief-body-expansion w-full"
    ):
        ui.markdown(brief.body)


def build_briefs_panel(
    *, on_open_in_research: Callable[[BriefRow], None]
) -> ListDetailPanel:
    """Briefs tab panel — generic ListDetailPanel + brief-specific renderers."""
    return build_list_detail_panel(
        ListDetailConfig(
            title="Briefs",
            fetch_list=data.list_briefs,
            fetch_detail=data.read_brief,
            summary_key=lambda b: b.brief_id,
            render_row=_render_brief_row,
            render_detail=lambda b: _render_brief_detail(
                b, on_open_in_research=on_open_in_research
            ),
            filters=[
                FilterChip("All", lambda _b: True),
                FilterChip("Published", lambda b: b.status == "published"),
                FilterChip("Executed", lambda b: b.status == "executed"),
            ],
            empty_state_text=(
                "No briefs yet — they appear here after a voice reception session."
            ),
        )
    )
