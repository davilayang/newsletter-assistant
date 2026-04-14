#!/usr/bin/env python3
"""Extract color tokens from a shadcn.io theme preview page.

How to use:
  1. Browse https://www.shadcn.io/themes and pick a theme
  2. Copy the preview URL (click "Open in new tab" or navigate to
     https://www.shadcn.io/preview/themes/<slug>)
  3. Run this script:

     python scripts/extract_shadcn_theme.py https://www.shadcn.io/preview/themes/<slug> > config/themes/<slug>.yaml

  4. Review the output:
     - oklch tokens (light/dark) are extracted automatically
     - Quasar hex colors are auto-converted from dark-mode oklch tokens
     - Component color mappings use sensible defaults — adjust per theme
       (e.g. chip_outline for dark themes, fab_mic_text for light-accent themes)

  5. Activate: set THEME=<slug> in .env (or change _DEFAULT_THEME in theme.py)

Alternative inputs:
  python scripts/extract_shadcn_theme.py theme.html      # from saved HTML file
  pbpaste | python scripts/extract_shadcn_theme.py        # from clipboard (macOS)
"""

import math
import re
import sys
import urllib.request

from html.parser import HTMLParser


def oklch_to_hex(oklch_str: str) -> str | None:
    """Convert an oklch() CSS string to a hex color code.

    Conversion path:
      oklch → oklab (polar to cartesian)
      oklab → linear sRGB (via the standard 3x3 matrix + cube-root nonlinearity)
      linear sRGB → sRGB (gamma encoding)
      sRGB → hex

    Args:
        oklch_str: A CSS oklch string, e.g. ``"oklch(0.21 0.006 285.89)"``.

    Returns:
        A hex string like ``"#1a1a2e"``, or ``None`` if the input cannot be
        parsed.
    """
    m = re.match(
        r"oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\)",
        oklch_str.strip(),
    )
    if not m:
        return None

    L = float(m.group(1))
    C = float(m.group(2))
    H = float(m.group(3))

    # oklch → oklab (polar → cartesian)
    h_rad = math.radians(H)
    a = C * math.cos(h_rad)
    b = C * math.sin(h_rad)

    # oklab → linear sRGB
    # Step 1: oklab → LMS (cube roots)
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b

    # Step 2: LMS (cube roots) → LMS
    l_lin = l_ ** 3
    m_lin = m_ ** 3
    s_lin = s_ ** 3

    # Step 3: LMS → linear sRGB (standard oklab matrix)
    r_lin = +4.0767416621 * l_lin - 3.3077115913 * m_lin + 0.2309699292 * s_lin
    g_lin = -1.2684380046 * l_lin + 2.6097574011 * m_lin - 0.3413193965 * s_lin
    b_lin = -0.0041960863 * l_lin - 0.7034186147 * m_lin + 1.7076147010 * s_lin

    # linear sRGB → sRGB (gamma encoding)
    def gamma(c: float) -> float:
        c = max(0.0, min(1.0, c))  # clamp to [0, 1] before gamma
        if c <= 0.0031308:
            return 12.92 * c
        return 1.055 * (c ** (1.0 / 2.4)) - 0.055

    r = gamma(r_lin)
    g = gamma(g_lin)
    b_val = gamma(b_lin)

    # sRGB floats → 8-bit hex
    ri = round(r * 255)
    gi = round(g * 255)
    bi = round(b_val * 255)

    return f"#{ri:02x}{gi:02x}{bi:02x}"


class ThemeExtractor(HTMLParser):
    """Parse shadcn preview HTML and extract color tokens from inline styles."""

    def __init__(self) -> None:
        super().__init__()
        self.modes: dict[str, dict[str, str]] = {}
        self._current_mode: str | None = None
        self._pending_button_color: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        style = dict(attrs).get("style", "")
        if not style:
            return

        # Main extraction: CSS custom properties from the mode preview divs
        if "--background:" in style:
            tokens: dict[str, str] = {}
            for match in re.finditer(r"--([\w-]+):\s*(oklch\([^)]+\))", style):
                tokens[match.group(1)] = match.group(2)

            if not tokens:
                return

            # First match is light, second is dark
            if not self.modes:
                self._current_mode = "light"
            elif "light" in self.modes and "dark" not in self.modes:
                self._current_mode = "dark"
            else:
                return

            self.modes[self._current_mode] = tokens
            return

        # Infer destructive-foreground from rendered Destructive button
        if tag == "button" and self._current_mode:
            color_match = re.search(r"color:\s*(#[0-9a-fA-F]{3,6}|oklch\([^)]+\))", style)
            bg_match = re.search(r"background:\s*oklch\([^)]+\)", style)
            if color_match and bg_match:
                self._pending_button_color = color_match.group(1)

    def handle_data(self, data: str) -> None:
        # If this text is "Destructive" and we have a pending button color,
        # use it as destructive-foreground for the current mode.
        if (
            data.strip() == "Destructive"
            and self._pending_button_color
            and self._current_mode
        ):
            color = self._pending_button_color
            # Convert common hex values to oklch
            hex_to_oklch = {"#fff": "oklch(1 0 0)", "#ffffff": "oklch(1 0 0)",
                            "#000": "oklch(0 0 0)", "#000000": "oklch(0 0 0)"}
            oklch_val = hex_to_oklch.get(color.lower(), color)
            self.modes[self._current_mode]["destructive-foreground"] = oklch_val
        self._pending_button_color = None


def extract_title(html: str) -> str:
    """Extract theme name from the page."""
    m = re.search(r"<h1[^>]*>([^<]+)</h1>", html)
    if m:
        return m.group(1).replace(" Theme", "").strip()
    return "unknown"


def extract_description(html: str) -> str:
    """Extract theme description."""
    m = re.search(r'text-muted-foreground[^>]*>([^<]+)<', html)
    if m:
        return m.group(1).strip()
    return ""


def to_yaml(name: str, description: str, modes: dict[str, dict[str, str]]) -> str:
    """Generate theme YAML from extracted tokens."""
    slug = name.lower().replace(" ", "-")
    lines = [
        f"# {name} — {description}",
        f"# Source: https://www.shadcn.io/theme/{slug}",
        "",
        f"name: {name}",
        f"description: {description}",
        f"source: https://www.shadcn.io/theme/{slug}",
        "schema_version: 1",
        "",
        "# ── OKLCH color tokens ──────────────────────────────────────────────────────",
        "# Injected as CSS custom properties (--clr-*) for :root and body.body--dark.",
        "# Chat bubble tokens are auto-derived by theme.py from standard tokens.",
        "# destructive-foreground is inferred from the rendered Destructive button.",
        "",
    ]

    # Standard tokens in display order
    standard_order = [
        "background", "foreground",
        "card", "card-foreground",
        "popover", "popover-foreground",
        "primary", "primary-foreground",
        "secondary", "secondary-foreground",
        "muted", "muted-foreground",
        "accent", "accent-foreground",
        "destructive", "destructive-foreground",
        "border", "input", "ring",
        "sidebar", "sidebar-foreground",
        "sidebar-primary", "sidebar-primary-foreground",
        "sidebar-accent", "sidebar-accent-foreground",
        "sidebar-border", "sidebar-ring",
    ]

    # Non-color token prefixes to skip
    skip_prefixes = ("chart-", "font-", "spacing", "radius")

    for mode in ("light", "dark"):
        tokens = modes.get(mode, {})
        lines.append(f"{mode}:")

        # Standard tokens first
        for token in standard_order:
            if token in tokens:
                value = tokens[token]
                lines.append(f'  {token + ":":<28s} "{value}"')

        # Then any remaining tokens not in standard order (skip non-color)
        for token, value in tokens.items():
            if token in standard_order:
                continue
            if any(token.startswith(p) for p in skip_prefixes):
                continue
            lines.append(f'  {token + ":":<28s} "{value}"')

        lines.append("")

    # Quasar section — auto-convert dark-mode oklch tokens to hex
    dark_tokens = modes.get("dark", {})

    def _hex(token: str, fallback: str) -> str:
        oklch_val = dark_tokens.get(token, "")
        converted = oklch_to_hex(oklch_val) if oklch_val else None
        return converted if converted else fallback

    q_primary = _hex("primary", "#TODO")
    q_secondary = _hex("secondary", "#TODO")
    q_accent = _hex("accent", "#TODO")
    q_negative = _hex("destructive", "#TODO")

    lines.extend([
        "# ── Quasar hex colors ───────────────────────────────────────────────────────",
        "# Quasar's JS color system requires hex. Fed to ui.colors().",
        "# primary/secondary/accent/negative are auto-converted from dark-mode oklch tokens.",
        "# info/warning/positive are Material Design defaults — adjust per theme.",
        "",
        "quasar:",
        f'  primary:    "{q_primary}"',
        f'  secondary:  "{q_secondary}"',
        f'  accent:     "{q_accent}"',
        f'  negative:   "{q_negative}"',
        '  info:       "#2196F3"',
        '  warning:    "#FF9800"',
        '  positive:   "#4CAF50"',
        "",
        "# ── Component color mappings ────────────────────────────────────────────────",
        "# Quasar utility class names for Python code. Adjust per theme.",
        "",
        "components:",
        '  btn_connect:         "primary"',
        '  btn_disconnect:      "negative"',
        '  btn_fetch:           "primary"',
        '  btn_save:            "primary"',
        '  btn_delete:          "negative"',
        '  chip_fill:           "primary"',
        '  chip_outline:        "grey-7"    # TODO: adjust for dark themes where grey-7 may be invisible',
        '  fab_mic_active:      "bg-positive"',
        '  fab_mic_muted:       "bg-negative"',
        '  fab_mic_text:        "text-white"  # icon color on FAB — use "text-dark" for light-accent themes',
    ])

    return "\n".join(lines) + "\n"


def fetch_url(url: str) -> str:
    """Fetch HTML from a URL (use the preview URL, e.g. /preview/themes/doom-64)."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode()


def main() -> None:
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        if arg.startswith("http://") or arg.startswith("https://"):
            print(f"# Fetching {arg} ...", file=sys.stderr)
            html = fetch_url(arg)
        else:
            with open(arg) as f:
                html = f.read()
    else:
        html = sys.stdin.read()

    extractor = ThemeExtractor()
    extractor.feed(html)

    if not extractor.modes:
        print("ERROR: No theme tokens found in the HTML.", file=sys.stderr)
        print("Make sure you're passing the full HTML from a shadcn.io theme preview page.", file=sys.stderr)
        sys.exit(1)

    name = extract_title(html)
    description = extract_description(html)

    print(f"# Extracted {len(extractor.modes)} mode(s) for '{name}'", file=sys.stderr)
    for mode, tokens in extractor.modes.items():
        print(f"#   {mode}: {len(tokens)} tokens", file=sys.stderr)

    yaml_output = to_yaml(name, description, extractor.modes)
    print(yaml_output)


if __name__ == "__main__":
    main()
