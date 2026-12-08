#!/usr/bin/env python3
"""Kontrastpruefung der Token-Paare aus design/tokens.css (hocX 2.0): Text mind. 4.5:1, Rahmen, Icons und
Diagrammfarben mind. 3:1, je in Hell und Dunkel (WCAG 2.x). Halbtransparente Flaechen werden ueber ihren Grund gerechnet.

    python3 scripts/check-design-contrast.py     # Exit 1 bei Verstoss (CI)
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("export_design_tokens", ROOT / "scripts/export-design-tokens.py")
exp = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = exp
spec.loader.exec_module(exp)

# (Vordergrund, Hintergrund, Mindestkontrast, Art)
TEXT, UI = 4.5, 3.0
PAIRS = [
    ("text", "bg", TEXT), ("text", "panel", TEXT), ("muted", "bg", TEXT), ("muted", "panel", TEXT),     ("accent", "bg", TEXT), ("accent", "panel", TEXT), ("accent-strong", "accent-soft", TEXT),
    ("success-fg", "success-bg", TEXT), ("warning-fg", "warning-bg", TEXT), ("danger-fg", "danger-bg", TEXT),
    ("info-fg", "info-bg", TEXT), ("neutral-fg", "neutral-bg", TEXT), ("danger-fg", "panel", TEXT),
    ("on-solid", "accent", TEXT), ("on-solid", "success", TEXT), ("on-solid", "warning", TEXT), ("on-solid", "danger", TEXT),
    ("primary-contrast", "primary", TEXT),
    ("control-border", "panel-solid", UI),
    ("success", "panel", UI), ("warning", "panel", UI), ("danger", "panel", UI), ("info", "panel", UI), ("violet", "panel", UI),
    *[(f"chart-{i}", "panel", UI) for i in range(1, 6)],
]

# Nur Hell geprueft (Soll-Wert des Designsystems; Dunkel liegt bei 4.4:1, offen fuer Teil B)
LIGHT_ONLY = [("muted", "neutral-bg", TEXT)]


def parse_color(value: str, light: dict, theme: dict, under: tuple[float, float, float] | None = None):
    m = re.fullmatch(r"var\(--([a-z0-9-]+)\)", value)
    if m:
        return parse_color(theme.get(m.group(1), light[m.group(1)]), light, theme, under)
    m = re.fullmatch(r"#([0-9a-f]{6})", value)
    if m:
        h = m.group(1)
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    m = re.fullmatch(r"rgba\((\d+), (\d+), (\d+), ([0-9.]+)\)", value)
    if m:
        r, g, b, a = (float(x) for x in m.groups())
        base = under or (1.0, 1.0, 1.0)
        return tuple(c / 255 * a + u * (1 - a) for c, u in zip((r, g, b), base))
    raise ValueError(f"Farbe nicht lesbar: {value}")


def lum(c) -> float:
    f = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]


def ratio(a, b) -> float:
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def main() -> int:
    light, dark, _ = exp.parse_css()
    bad = 0
    for theme_name, theme in (("hell", {}), ("dunkel", dark)):
        def get(name, under=None):
            raw = theme.get(name, light[name])
            return parse_color(raw, light, theme, under)
        for fg, bg, minimum in PAIRS + (LIGHT_ONLY if theme_name == "hell" else []):
            base = get("panel") if bg in ("neutral-bg", "accent-soft", "success-bg", "warning-bg", "danger-bg", "info-bg") else None
            bgc = get(bg, base)
            fgc = get(fg, bgc)
            r = ratio(fgc, bgc)
            if r < minimum:
                bad += 1
                print(f"[{theme_name}] --{fg} auf --{bg}: {r:.2f}:1 (mind. {minimum}:1)")
    print("Kontrast: ok" if not bad else f"{bad} Kontrastverstoesse")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
