# eval/replay/render.py
# Side-by-side column rendering helpers for replay notebooks.
#
# Status: this module was deferred in the original `eval.replay`
# review (see README "Out (defer until a real consumer needs it)" —
# `render.py` extraction was on that list). The deferred rule:
# "If you find yourself reaching for one of the deferred pieces twice
# in a row, that's the signal to build it." Four notebooks
# (`dump__turn`, `dump_exact__turn`, `ab_prompt__session`,
# `ab_tieback__turn`) had inline copies of the same 8-line HTML
# helper — past the signal threshold.
#
# `ab_subagent__turn` uses a different layout (grid + shape-colored
# cells, not flex columns) and stays inline by design — this module
# is for the column-row idiom only.

import html as _html

from typing import Iterable

# `IPython` is in the optional `notebooks` extra, not eval's core deps.
# Import lazily inside `display_columns` so importing `eval.replay` from
# production or test code (which doesn't carry the notebooks extra) doesn't
# fail. `column_html` / `columns_row_html` return strings and don't need it.


def column_html(
    label: str,
    text: str,
    *,
    accent: str = "#fafafa",
    strip: bool = True,
) -> str:
    """Return one HTML column block: label header + monospace pre-wrap body.

    `strip=True` (default) trims leading/trailing whitespace from `text`
    so the column doesn't render with awkward gaps. Set False when you
    intentionally want whitespace preserved (e.g. comparing whitespace-
    sensitive outputs).
    """
    body = text.strip() if strip else text
    return (
        f'<div style="flex:1; min-width:0; padding:0.5em; border:1px solid #ccc; '
        f'border-radius:4px; margin:0.25em; background:{accent};">'
        f'<h4 style="margin-top:0;">{_html.escape(label)}</h4>'
        f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.85em; line-height:1.4;">'
        f"{_html.escape(body)}</pre></div>"
    )


def columns_row_html(columns: Iterable[str]) -> str:
    """Wrap rendered columns in a horizontal flex row."""
    return (
        '<div style="display:flex; flex-direction:row; gap:0.5em;">'
        + "".join(columns)
        + "</div>"
    )


# Default accent palette — readable on light backgrounds, distinguishable
# at a glance. Override per-call when a notebook wants a different
# semantic colour (e.g. recorded-vs-replayed using warm tones).
DEFAULT_ACCENTS: tuple[str, ...] = ("#fff5f5", "#f5fff7", "#fafafa", "#f5f1e8")


def display_columns(
    *named_columns: tuple[str, str],
    accents: Iterable[str] | None = None,
    strip: bool = True,
) -> None:
    """Convenience: build columns from (label, text) pairs and display.

    >>> display_columns(("v2", resp_v2), ("v3", resp_v3))

    `accents` defaults to `DEFAULT_ACCENTS` cycling. Pass an explicit
    iterable when a specific colour mapping matters
    (e.g. `accents=["#fff5f5", "#f5fff7", "#f5f1e8"]` for
    `a / b / recorded`).
    """
    from IPython.display import HTML, display  # lazy: optional notebooks extra

    accent_iter = list(accents) if accents is not None else list(DEFAULT_ACCENTS)
    cols = [
        column_html(label, text, accent=accent_iter[i % len(accent_iter)], strip=strip)
        for i, (label, text) in enumerate(named_columns)
    ]
    display(HTML(columns_row_html(cols)))
