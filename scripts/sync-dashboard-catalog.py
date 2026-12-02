#!/usr/bin/env python3
"""Generiert den Dashboard-Katalog (Widgets, Schwerpunkte, Schnellaktionen, 1.12) für Backend und
Frontend aus permissions/dashboard-widgets.json.

    python3 scripts/sync-dashboard-catalog.py            # generieren
    python3 scripts/sync-dashboard-catalog.py --check    # nur prüfen (Exit 1 bei Abweichung), für CI

Prüft dabei: jede genannte Berechtigung steht in permissions/catalog.json, jedes Feature in
permissions/features.json, Schwerpunkte nennen nur bekannte Widgets und Grössen, jedes Widget
hat Übersetzungen (frontend/messages/<locale>/dashboard.json, widgets.<id>.title/description/empty).
Das Frontend bekommt die Rechte-Zuordnung bewusst nicht: was ein Konto sieht, liefert nur
GET /api/dashboard (keine Berechtigungsschlüssel in der Oberfläche).
"""
from __future__ import annotations

import json
import pprint
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "permissions/dashboard-widgets.json"
PERMISSIONS_SOURCE = ROOT / "permissions/catalog.json"
FEATURES_SOURCE = ROOT / "permissions/features.json"
LOCALES_SOURCE = ROOT / "i18n/locales.json"
PY_TARGET = ROOT / "backend/app/core/dashboard_catalog_generated.py"
TS_TARGET = ROOT / "frontend/lib/dashboard-catalog.generated.ts"

HEADER = "GENERATED FILE - do not edit by hand. Source of truth: permissions/dashboard-widgets.json (repo root)."
REGEN = "Regenerate with: python3 scripts/sync-dashboard-catalog.py"
ID_PATTERN = re.compile(r"^[a-z][a-z_]*$")


def _fail(message: str) -> None:
    print(f"Dashboard-Katalog: {message}", file=sys.stderr)
    raise SystemExit(1)


def load_source() -> dict:
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    permissions = {entry["key"] for entry in json.loads(PERMISSIONS_SOURCE.read_text(encoding="utf-8"))["permissions"]}
    features = {entry["code"] for entry in json.loads(FEATURES_SOURCE.read_text(encoding="utf-8"))["features"]}
    sizes = data["sizes"]
    if not isinstance(data.get("layout_version"), int) or data["layout_version"] < 1:
        _fail("layout_version fehlt oder ist kleiner als 1")
    widget_ids: list[str] = []
    for widget in data["widgets"]:
        wid = widget["id"]
        if not ID_PATTERN.match(wid) or wid in widget_ids:
            _fail(f"ungültige oder doppelte Widget-ID {wid!r}")
        widget_ids.append(wid)
        for key in [*widget["visible"], *widget["actions"].values()]:
            if key not in permissions:
                _fail(f"Widget {wid}: unbekannte Berechtigung {key!r}")
        if widget["feature"] is not None and widget["feature"] not in features:
            _fail(f"Widget {wid}: unbekanntes Feature {widget['feature']!r}")
        if not widget["sizes"] or any(size not in sizes for size in widget["sizes"]) or widget["default_size"] not in widget["sizes"]:
            _fail(f"Widget {wid}: Grössen ungültig")
    actions = data["quick_actions"]
    for code, action in actions.items():
        if action["permission"] not in permissions or (action["feature"] is not None and action["feature"] not in features):
            _fail(f"Schnellaktion {code}: unbekannte Berechtigung oder Feature")
    focus_ids: list[str] = []
    widgets = {widget["id"]: widget for widget in data["widgets"]}
    for focus in data["focus"]:
        fid = focus["id"]
        if not ID_PATTERN.match(fid) or fid in focus_ids:
            _fail(f"ungültige oder doppelte Schwerpunkt-ID {fid!r}")
        focus_ids.append(fid)
        if any(key not in permissions for key in focus["when"]):
            _fail(f"Schwerpunkt {fid}: unbekannte Berechtigung")
        if len(focus["widgets"]) > data["max_default_widgets"]:
            _fail(f"Schwerpunkt {fid}: mehr als {data['max_default_widgets']} Widgets")
        for wid, size in focus["widgets"]:
            if wid not in widgets or size not in widgets[wid]["sizes"]:
                _fail(f"Schwerpunkt {fid}: Widget {wid!r} oder Grösse {size!r} ungültig")
        for hero in (focus["hero"], focus.get("hero_after_setup")):
            if hero is not None and hero not in widgets:
                _fail(f"Schwerpunkt {fid}: unbekanntes Hero-Widget {hero!r}")
        if any(code not in actions for code in focus["quick_actions"]):
            _fail(f"Schwerpunkt {fid}: unbekannte Schnellaktion")
    if data["focus"][-1]["when"]:
        _fail("der letzte Schwerpunkt (Rückfall) darf keine Bedingung haben")
    return data


def check_translations(data: dict) -> list[str]:
    problems: list[str] = []
    locales = [entry["code"] if isinstance(entry, dict) else entry for entry in json.loads(LOCALES_SOURCE.read_text(encoding="utf-8"))["locales"]]
    for locale in locales:
        path = ROOT / f"frontend/messages/{locale}/dashboard.json"
        messages = json.loads(path.read_text(encoding="utf-8"))
        widgets = messages.get("widgets", {})
        for widget in data["widgets"]:
            entry = widgets.get(widget["id"], {})
            for key in ("title", "description", "empty"):
                if not entry.get(key):
                    problems.append(f"{path.relative_to(ROOT)}: widgets.{widget['id']}.{key} fehlt")
        for focus in data["focus"]:
            if not messages.get("focus", {}).get(focus["id"]):
                problems.append(f"{path.relative_to(ROOT)}: focus.{focus['id']} fehlt")
        for code in data["quick_actions"]:
            if not messages.get("quickActions", {}).get(code):
                problems.append(f"{path.relative_to(ROOT)}: quickActions.{code} fehlt")
    return problems


def render_python(data: dict) -> str:
    body = pprint.pformat({key: value for key, value in data.items() if not key.startswith("$")}, width=120, sort_dicts=False)
    return f'"""{HEADER}\n{REGEN}\n"""\n\nCATALOG = {body}\n'


def render_typescript(data: dict) -> str:
    ids = ", ".join(f'"{widget["id"]}"' for widget in data["widgets"])
    focus = ", ".join(f'"{entry["id"]}"' for entry in data["focus"])
    actions = ", ".join(f'"{code}"' for code in data["quick_actions"])
    sizes = ", ".join(f'"{size}"' for size in data["sizes"])
    columns = ", ".join(f"{size}: {cols}" for size, cols in data["sizes"].items())
    widget_sizes = "\n".join(f'  {widget["id"]}: [{", ".join(chr(34) + size + chr(34) for size in widget["sizes"])}],' for widget in data["widgets"])
    return (
        f"// {HEADER}\n// {REGEN}\n// Bewusst ohne Berechtigungen: was ein Konto sieht, liefert GET /api/dashboard.\n\n"
        f"export const DASHBOARD_LAYOUT_VERSION = {data['layout_version']};\n\n"
        f"export const DASHBOARD_WIDGET_IDS = [{ids}] as const;\nexport type DashboardWidgetId = (typeof DASHBOARD_WIDGET_IDS)[number];\n\n"
        f"export const DASHBOARD_FOCUS_IDS = [{focus}] as const;\nexport type DashboardFocusId = (typeof DASHBOARD_FOCUS_IDS)[number];\n\n"
        f"export const DASHBOARD_QUICK_ACTIONS = [{actions}] as const;\nexport type DashboardQuickAction = (typeof DASHBOARD_QUICK_ACTIONS)[number];\n\n"
        f"export const DASHBOARD_SIZES = [{sizes}] as const;\nexport type DashboardWidgetSize = (typeof DASHBOARD_SIZES)[number];\n\n"
        f"/** Spalten im 12er-Raster je Grösse */\nexport const DASHBOARD_SIZE_COLUMNS: Record<DashboardWidgetSize, number> = {{ {columns} }};\n\n"
        f"/** Erlaubte Grössen je Widget */\nexport const DASHBOARD_WIDGET_SIZES: Record<DashboardWidgetId, readonly DashboardWidgetSize[]> = {{\n{widget_sizes}\n}};\n"
    )


def main() -> int:
    check = "--check" in sys.argv[1:]
    data = load_source()
    outputs = {PY_TARGET: render_python(data), TS_TARGET: render_typescript(data)}
    problems = check_translations(data)
    stale = [path for path, content in outputs.items() if not path.exists() or path.read_text(encoding="utf-8") != content]
    if check:
        for path in stale:
            problems.append(f"{path.relative_to(ROOT)} ist nicht aktuell ({REGEN})")
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        print("Dashboard-Katalog: ok")
        return 0
    for path in stale:
        path.write_text(outputs[path], encoding="utf-8")
        print(f"geschrieben: {path.relative_to(ROOT)}")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
