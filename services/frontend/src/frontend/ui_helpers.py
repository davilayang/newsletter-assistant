# src/frontend/ui_helpers.py
# Shared UI primitives for the NiceGUI frontend.

from collections.abc import Awaitable, Callable

from nicegui import ui

from .theme import theme

# ── Constants ────────────────────────────────────────────────────────────────

# Enter sends message, Shift+Enter inserts newline.
ENTER_TO_SEND_JS = "(e) => { if (e.shiftKey) return; e.preventDefault(); emit(); }"

# Standard markdown2 extras for rendering Claude/assistant output.
MARKDOWN_EXTRAS = ["fenced-code-blocks", "tables", "strike", "task_list"]


# ── Helpers ──────────────────────────────────────────────────────────────────


def drawer_section(title: str) -> None:
    """Render a drawer section separator + header label."""
    ui.separator().classes("q-my-lg separator-subtle")
    ui.label(title).classes("text-overline text-weight-bold text-grey q-mb-xs")


def confirm_delete_dialog(
    on_confirm: Callable[[], Awaitable[None]],
    title: str = "Delete this item?",
    subtitle: str = "This cannot be undone.",
) -> tuple[ui.dialog, ui.label, ui.label]:
    """Build a reusable delete confirmation dialog.

    Returns ``(dialog, title_label, subtitle_label)`` so callers can update
    text before calling ``dialog.open()``.
    """
    with ui.dialog() as dlg, ui.card().classes("content-card").style(
        "max-width: min(420px, 90vw); width: 100%"
    ):
        title_lbl = ui.label(title).classes("text-subtitle1")
        subtitle_lbl = ui.label(subtitle).classes("text-caption text-grey")

        async def _on_delete() -> None:
            dlg.close()
            await on_confirm()

        with ui.row().classes("q-mt-sm justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            ui.button("Delete", on_click=_on_delete).props(
                f"unelevated color={theme.component('btn_delete')}"
            )

    return dlg, title_lbl, subtitle_lbl


def scroll_to_bottom(element_id: str) -> None:
    """Scroll an element to the bottom, deferred to after Vue DOM flush."""
    ui.run_javascript(
        "requestAnimationFrame(() => {"
        f"  const el = document.getElementById('{element_id}');"
        "  if (el) el.scrollTop = el.scrollHeight;"
        "});"
    )
