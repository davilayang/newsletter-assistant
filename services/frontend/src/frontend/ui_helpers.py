# src/frontend/ui_helpers.py
# Shared UI primitives for the NiceGUI frontend.

from collections.abc import Awaitable, Callable
from datetime import date

from dateutil import parser as dateutil_parser
from nicegui import ui

from .theme import theme

# ── Constants ────────────────────────────────────────────────────────────────

# Enter sends message, Shift+Enter inserts newline.
ENTER_TO_SEND_JS = "(e) => { if (e.shiftKey) return; e.preventDefault(); emit(); }"

# Standard markdown2 extras for rendering Claude/assistant output.
MARKDOWN_EXTRAS = ["fenced-code-blocks", "tables", "strike", "task_list"]


def parse_flexible_date(value: str | None) -> date | None:
    """Parse a date string in any common format, returning a date or None.

    Raises ``ValueError`` if *value* is non-empty but unparseable.
    """
    if not value or not value.strip():
        return None
    return dateutil_parser.parse(value).date()


# ── Helpers ──────────────────────────────────────────────────────────────────


def drawer_section(title: str) -> None:
    """Render a drawer section separator + header label."""
    ui.separator().classes("q-my-lg separator-subtle")
    ui.label(title).classes("text-overline text-weight-bold text-grey q-mb-xs")


def copyable[E: ui.element](el: E, text: str, what: str = "ID") -> E:
    """Make *el* copy *text* to the clipboard on click (or Enter when focused),
    with a toast naming *what*.

    *text* may differ from what *el* displays (e.g. a full id behind a short
    one, or a value the display ellipsises). The Clipboard API needs a secure
    context (HTTPS or localhost); over plain HTTP the copy silently does nothing.
    """

    def _copy() -> None:
        ui.clipboard.write(text)
        ui.notify(f"{what} copied", type="positive")

    if isinstance(el, ui.chip):
        el.props("clickable")  # QChip emits no click event without it
    el.classes("cursor-pointer").tooltip("Click to copy")
    el.on("click", _copy).on("keydown.enter", _copy)
    return el


def meta_row(label: str, value: str, *, mono: bool = False, what: str = "") -> ui.row:
    """One-line labelled metadata row (e.g. URL, content ID) whose whole area
    copies the full *value*; the displayed value is ellipsised by CSS.

    The row carries the marker ``copy-<what>`` (lower-cased, dashed) so tests
    and callers can find the click target rather than its inner label.
    """
    what = what or label
    row = (
        ui.row()
        .classes("meta-row items-center no-wrap w-full")
        .props(f'role=button tabindex=0 aria-label="Copy {what}"')
        .mark("copy-" + what.lower().replace(" ", "-"))
    )
    with row:
        ui.label(label).classes("meta-label")
        ui.label(value).classes("meta-value" + (" meta-mono" if mono else ""))
        ui.icon("content_copy").classes("meta-icon").props("aria-hidden=true")
    return copyable(row, value, what)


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


def add_chat_message(
    role: str,
    text: str,
    stamp: str | None = None,
    *,
    container: ui.column | None = None,
    name: str = "Assistant",
) -> ui.element:
    """Render a chat message bubble into *container* (or the current context).

    Supports three roles:
    - ``"user"`` — right-aligned bubble with sender "You"
    - ``"tool_call"`` — compact accent-bordered tool call display
    - anything else — left-aligned assistant bubble with configurable *name*

    Returns the outermost wrapper element so callers can append siblings (e.g.
    a usage-stats label) that stay visually attached to the bubble.
    """
    is_user = role == "user"
    is_tool = role == "tool_call"

    ctx = (
        container
        if container is not None
        else ui.element("span").style("display:contents")
    )
    with ctx:
        if is_tool:
            wrapper = (
                ui.element("div")
                .classes("q-px-xs q-py-none text-caption text-grey")
                .style(
                    "border-left:2px solid var(--clr-accent);"
                    " padding-left:6px; display:flex; align-items:start;"
                    " gap:4px; width:100%; margin-top:-4px;"
                    " line-height:1.2"
                )
                .props('aria-label="Tool call"')
            )
            with wrapper:
                ui.icon("build", size="13px").style("color: var(--clr-accent)").props(
                    'aria-hidden="true"'
                ).style("margin-top:1px; flex-shrink:0")
                ui.label(text).style(
                    "font-family:monospace; font-size:0.7rem;"
                    " word-break:break-all; overflow-wrap:anywhere;"
                    " min-width:0; flex:1;"
                    " display:-webkit-box; -webkit-line-clamp:4;"
                    " -webkit-box-orient:vertical; overflow:hidden"
                )
        else:
            if is_user:
                cls = "chat-msg-user"
            elif role == "error":
                cls = "chat-msg-error"
            else:
                cls = "chat-msg-assistant"
            kwargs: dict = {
                "text": text,
                "name": "You" if is_user else name,
                "sent": is_user,
            }
            if stamp is not None:
                kwargs["stamp"] = stamp
            # Wrap in a block div so a usage label can be appended as a
            # direct child that inherits the bubble's left alignment.
            wrapper = ui.element("div").style("width:100%")
            with wrapper:
                ui.chat_message(**kwargs).classes(cls)
    return wrapper


def scroll_to_bottom(element_id: str) -> None:
    """Scroll an element to the bottom, deferred to after Vue DOM flush."""
    import json

    safe_id = json.dumps(element_id)
    ui.run_javascript(
        "requestAnimationFrame(() => {"
        f"  const el = document.getElementById({safe_id});"
        "  if (el) el.scrollTop = el.scrollHeight;"
        "});"
    )
