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
_SCHEMA_VERSION = 1
_REQUIRED_SECTIONS = {"name", "light", "dark", "quasar", "components"}
_REQUIRED_COMPONENTS = {
    "btn_connect",
    "btn_disconnect",
    "btn_fetch",
    "btn_save",
    "btn_delete",
    "chip_fill",
    "chip_outline",
    "fab_mic_active",
    "fab_mic_muted",
    "fab_mic_text",
}


class Theme:
    """Loads a theme YAML and provides typed accessors for the frontend."""

    def __init__(self, name: str | None = None) -> None:
        name = name or os.environ.get("THEME", _DEFAULT_THEME)
        path = _THEMES_DIR / f"{name}.yaml"
        try:
            with path.open() as f:
                self._data: dict = yaml.safe_load(f)
        except FileNotFoundError:
            available = sorted(p.stem for p in _THEMES_DIR.glob("*.yaml"))
            raise FileNotFoundError(
                f"Theme '{name}' not found at {path}. Available: {available}"
            ) from None

        self._apply_defaults()
        self._validate(path)

    def _apply_defaults(self) -> None:
        """Derive missing tokens from standard ones so theme YAMLs only need
        the standard shadcn token set."""
        # Mapping: derived token → fallback standard token
        defaults = {
            "destructive-foreground": "foreground",
            "popover": "card",
            "popover-foreground": "card-foreground",
            "chat-user-bg": "secondary",
            "chat-user-text": "secondary-foreground",
            "chat-assistant-bg": "card",
            "chat-assistant-text": "card-foreground",
            "chat-error-bg": "destructive",
            "chat-error-text": "destructive-foreground",
        }
        for mode in ("light", "dark"):
            tokens = self._data.get(mode, {})
            for derived, fallback in defaults.items():
                if derived not in tokens and fallback in tokens:
                    tokens[derived] = tokens[fallback]

    def _validate(self, path: Path) -> None:
        version = self._data.get("schema_version")
        if version != _SCHEMA_VERSION:
            raise ValueError(
                f"Theme '{path.name}' has schema_version={version}, "
                f"expected {_SCHEMA_VERSION}"
            )
        missing = _REQUIRED_SECTIONS - self._data.keys()
        if missing:
            raise ValueError(
                f"Theme '{path.name}' missing required sections: {missing}"
            )
        missing_comp = _REQUIRED_COMPONENTS - self._data.get("components", {}).keys()
        if missing_comp:
            raise ValueError(
                f"Theme '{path.name}' missing required components: {missing_comp}"
            )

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
        """Look up a component color token (e.g. ``'btn_fetch'``)."""
        try:
            return self._data["components"][key]
        except KeyError:
            raise KeyError(
                f"Theme component '{key}' not found in '{self.name}'. "
                f"Available: {list(self._data['components'])}"
            ) from None


theme = Theme()
