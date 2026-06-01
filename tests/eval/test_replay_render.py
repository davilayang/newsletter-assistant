# tests/eval/test_replay_render.py

import pytest

from eval.replay.render import (
    DEFAULT_ACCENTS,
    column_html,
    columns_row_html,
    display_columns,
)


def test_column_html_includes_label_and_body() -> None:
    out = column_html("v3", "hello world")
    assert ">v3<" in out
    assert "hello world" in out


def test_column_html_escapes_html_in_label() -> None:
    out = column_html("<script>", "x")
    assert "<script>" not in out
    assert "&lt;script&gt;" in out


def test_column_html_escapes_html_in_body() -> None:
    out = column_html("ok", "<b>bold</b>")
    assert "<b>bold</b>" not in out
    assert "&lt;b&gt;bold&lt;/b&gt;" in out


def test_column_html_strips_body_by_default() -> None:
    out = column_html("ok", "   hello   ")
    assert ">   hello   <" not in out
    assert ">hello<" in out


def test_column_html_can_preserve_whitespace() -> None:
    out = column_html("ok", "   hello   ", strip=False)
    assert "   hello   " in out


def test_column_html_uses_accent() -> None:
    out = column_html("ok", "x", accent="#abcdef")
    assert "background:#abcdef" in out


def test_columns_row_html_wraps_in_flex_row() -> None:
    cols = [column_html("a", "1"), column_html("b", "2")]
    row = columns_row_html(cols)
    assert "display:flex" in row
    assert "flex-direction:row" in row
    # Both column blocks present
    assert row.count(">a<") == 1
    assert row.count(">b<") == 1


def test_display_columns_dispatches_to_ipython(monkeypatch) -> None:
    """`display_columns` calls IPython.display.display with an HTML payload.

    Patch the symbol at import site (the render module pulled `display`
    from IPython.display into its module namespace)."""
    IPython_display = pytest.importorskip("IPython.display")

    captured: list = []
    monkeypatch.setattr(IPython_display, "display", lambda obj: captured.append(obj))

    display_columns(("a", "1"), ("b", "2"))
    assert len(captured) == 1
    html_obj = captured[0]
    # IPython HTML object exposes `.data`
    assert hasattr(html_obj, "data")
    assert "flex-direction:row" in html_obj.data
    assert ">a<" in html_obj.data
    assert ">b<" in html_obj.data


def test_display_columns_cycles_default_accents(monkeypatch) -> None:
    IPython_display = pytest.importorskip("IPython.display")

    captured: list = []
    monkeypatch.setattr(IPython_display, "display", lambda obj: captured.append(obj))
    display_columns(("a", "1"), ("b", "2"), ("c", "3"))
    html_data = captured[0].data
    # First two accents from DEFAULT_ACCENTS should be in the markup
    assert f"background:{DEFAULT_ACCENTS[0]}" in html_data
    assert f"background:{DEFAULT_ACCENTS[1]}" in html_data
    assert f"background:{DEFAULT_ACCENTS[2]}" in html_data


def test_display_columns_honours_explicit_accents(monkeypatch) -> None:
    IPython_display = pytest.importorskip("IPython.display")

    captured: list = []
    monkeypatch.setattr(IPython_display, "display", lambda obj: captured.append(obj))
    display_columns(("a", "1"), ("b", "2"), accents=["#111111", "#222222"])
    html_data = captured[0].data
    assert "background:#111111" in html_data
    assert "background:#222222" in html_data
    # Default palette should NOT appear
    assert f"background:{DEFAULT_ACCENTS[0]}" not in html_data
