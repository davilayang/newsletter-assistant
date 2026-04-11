# src/frontend/theme.py
# Theme loader — reads a YAML theme definition and exposes CSS variables,
# Quasar color dicts, and component token lookups.
#
# To switch themes, change _DEFAULT_THEME or set THEME env var.
# To add a new theme, create config/themes/<name>.yaml with the same structure.

import os

from pathlib import Path

import yaml

_THEMES_DIR = Path(__file__).parents[4] / "config" / "themes"
_DEFAULT_THEME = "doom-64"


class Theme:
    """Loads a theme YAML and provides typed accessors for the frontend."""

    def __init__(self, name: str | None = None) -> None:
        name = name or os.environ.get("THEME", _DEFAULT_THEME)
        path = _THEMES_DIR / f"{name}.yaml"
        with path.open() as f:
            self._data: dict = yaml.safe_load(f)

    @property
    def name(self) -> str:
        return self._data["name"]

    @property
    def quasar_colors(self) -> dict[str, str]:
        """Dict for ``ui.colors(**theme.quasar_colors)``."""
        return dict(self._data["quasar"])

    @property
    def css(self) -> str:
        """CSS block setting ``--clr-*`` custom properties for light and dark."""
        lines = [":root {"]
        for token, value in self._data["light"].items():
            lines.append(f"  --clr-{token}: {value};")
        lines.append("}")
        lines.append("body.body--dark {")
        for token, value in self._data["dark"].items():
            lines.append(f"  --clr-{token}: {value};")
        lines.append("}")
        return "\n".join(lines)

    def component(self, key: str) -> str:
        """Look up a component color token (e.g. ``'chat_user_bg'``)."""
        return self._data["components"][key]


theme = Theme()
