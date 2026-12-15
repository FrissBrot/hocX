#!/usr/bin/env python3
"""Grössenbudget des Frontend-Builds: JS und CSS, die eine Seite beim ersten Laden braucht.

Läuft in der CI nach ``next build`` (Job ``frontend-build``) und meldet nur, es korrigiert nichts.
Gemessen wird je Route aus den Manifesten des Builds (Turbopack): die Einstiegs-Chunks aller
Segmente (Layouts + Seite) plus die gemeinsamen Root-Chunks, gzip-komprimiert wie im Browser.
Messwerte sind deterministisch (gleicher Build = gleiche Zahl), daher taugen sie als harte Grenze -
anders als Ladezeiten, die auf CI-Runnern schwanken (die misst die Test-Host-Abnahme, TH-22).

Rohes CSS je Route (``css_raw_kb``) nähert die Abnahme-Messung TH-22 an (Summe ``decodedBodySize``
aller .css-Ressourcen 3 s nach dem Laden, scripts/testhost/browser-checks.mjs). Der Browser lädt dabei
mehr als das Einstiegs-CSS der Route: Next.js lädt verlinkte Routen in der Seitenleiste vor (Prefetch)
und mit ihnen per <link rel="preload" as="style"> das CSS ihrer Layouts. Die immer sichtbaren Einträge
(PREFETCH_ROUTES) zählen darum hier mit. Fund 1.16.0: ohne sie mass diese Prüfung auf der Protokollseite
369 KB, die Abnahme 403 KB - die Differenz war todos.css aus dem Layout von «Meine Aufgaben».
CSS, das erst beim Öffnen eines Dialogs nachlädt (import(), next/dynamic), zählt in beiden nicht mit.
Genau wie die Abnahme misst das E2E-Spec frontend/e2e/css-page-weight.spec.ts (Produktions-Build, echter
Browser); es fängt auch Vorlade-Pfade, die diese statische Näherung nicht kennt.
Die feste Obergrenze ist die Abnahme-Grenze selbst und wird nie angehoben: Fund 1.14.0 (r116) - die
Grenze war hier auf 424 KB erhöht worden, die Protokollseite fiel erst in der Abnahme durch. Wächst eine
Seite darüber, Bereichs-CSS auslagern (design/DESIGN.md Abschnitt 10), Dialog-CSS in die nachgeladene
Komponente.

Budget: ``frontend/bundle-budget.json``. Eine Route über ihrem Budget lässt die Prüfung scheitern.
Wird eine Route bewusst grösser (neue Bibliothek, neue Funktion), das Budget im selben Change
anheben und im Commit begründen: ``--update`` schreibt die aktuellen Werte plus Reserve.

Usage: scripts/check-bundle-budget.py [--next-dir frontend/.next] [--budget frontend/bundle-budget.json] [--update]
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Reserve beim Neuschreiben des Budgets: kleine Änderungen sollen nicht sofort anschlagen,
# ein deutlicher Sprung (neue grosse Abhängigkeit, versehentlich globales CSS) schon.
HEADROOM = 1.10
# Feste Obergrenze für rohes CSS je Seite = FAIL-Grenze der Test-Host-Abnahme (TH-22, browser-checks.mjs).
# Nicht anheben: eine Seite darüber fällt in der Abnahme durch.
ABNAHME_CSS_RAW_KB = 400
MAX_CSS_RAW_KB = 400
assert MAX_CSS_RAW_KB <= ABNAHME_CSS_RAW_KB, "CSS-Obergrenze über der Abnahme-Grenze (TH-22)"
MANIFEST_RE = re.compile(r"=\s*(\{.*\})\s*;?\s*$", re.S)
# Immer sichtbare Einträge der Seitenleiste (components/ui/app-shell-nav.ts, Gruppe ohne Titel): Next.js
# lädt sie auf jeder Seite vor. Bei dynamischen Routen reicht das Vorladen bis zur ersten loading.tsx;
# deren Layouts (und ihr CSS) kommen mit, die Seite selbst nicht. Ohne loading.tsx lädt Next.js nichts
# vor (/my-events). Ändert sich die Navigation, hier nachführen; css-page-weight.spec.ts misst echt.
# Nicht erfasst: Links, die nur mit Daten erscheinen (z. B. Protokolle auf der Startseite).
PREFETCH_ROUTES = ("/", "/my-tasks", "/my-events")
APP_SRC = ROOT / "frontend" / "app"


def _prefetched_segment_keys(route: str, app_src: Path = APP_SRC) -> set[str]:
    """Manifest-Schlüssel (Layouts/Loading) bis zur ersten loading.tsx auf dem Weg zur Route."""
    parts = [part for part in route.strip("/").split("/") if part]
    keys: set[str] = set()
    current, prefix = app_src, "[project]/app"
    for depth in range(len(parts) + 1):
        if depth:
            current, prefix = current / parts[depth - 1], f"{prefix}/{parts[depth - 1]}"
        keys.update({f"{prefix}/layout", f"{prefix}/loading"})
        if any((current / f"loading{ext}").is_file() for ext in (".tsx", ".ts", ".jsx", ".js")):
            return keys
    return set()


def _gzip_size(path: Path, cache: dict[Path, int]) -> int:
    if path not in cache:
        cache[path] = len(gzip.compress(path.read_bytes(), compresslevel=9, mtime=0))
    return cache[path]


def _route_name(manifest: Path, app_dir: Path) -> str:
    relative = manifest.parent.relative_to(app_dir).as_posix()
    return "/" if relative == "." else f"/{relative}"


def measure(next_dir: Path) -> dict[str, dict[str, float]]:
    build_manifest = json.loads((next_dir / "build-manifest.json").read_text())
    root_js = list(build_manifest.get("rootMainFiles", [])) + list(build_manifest.get("polyfillFiles", []))
    app_dir = next_dir / "server" / "app"
    cache: dict[Path, int] = {}
    routes: dict[str, dict[str, float]] = {}
    manifests: dict[str, dict] = {}
    for manifest in sorted(app_dir.rglob("page_client-reference-manifest.js")):
        match = MANIFEST_RE.search(manifest.read_text())
        if match is None:
            raise SystemExit(f"Manifest nicht lesbar: {manifest}")
        manifests[_route_name(manifest, app_dir)] = json.loads(match.group(1))
    # CSS der Layouts, die der Browser auf jeder Seite über den Prefetch der Seitenleiste mitlädt
    prefetched_css = {
        entry["path"]
        for route in PREFETCH_ROUTES
        for key, entries in manifests.get(route, {}).get("entryCSSFiles", {}).items()
        if key in _prefetched_segment_keys(route)
        for entry in entries
        if not entry.get("inlined")
    }
    for route, data in manifests.items():
        js = set(root_js)
        for files in data.get("entryJSFiles", {}).values():
            js.update(files)
        css = {entry["path"] for entries in data.get("entryCSSFiles", {}).values() for entry in entries if not entry.get("inlined")}
        css |= prefetched_css
        routes[route] = {
            "js_gzip_kb": round(sum(_gzip_size(next_dir / file, cache) for file in js) / 1024, 1),
            "css_gzip_kb": round(sum(_gzip_size(next_dir / file, cache) for file in css) / 1024, 1),
            "css_raw_kb": round(sum((next_dir / file).stat().st_size for file in css) / 1024, 1),
        }
    if not routes:
        raise SystemExit(f"Keine Routen in {app_dir} gefunden - lief «next build»?")
    return routes


def _budget_for(measured: dict[str, float]) -> dict[str, int]:
    budget = {key: int(math.ceil(value * HEADROOM)) for key, value in measured.items()}
    budget["css_raw_kb"] = min(budget["css_raw_kb"], MAX_CSS_RAW_KB)
    return budget


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--next-dir", default=str(ROOT / "frontend" / ".next"))
    parser.add_argument("--budget", default=str(ROOT / "frontend" / "bundle-budget.json"))
    parser.add_argument("--update", action="store_true", help="Budget aus dem aktuellen Build neu schreiben")
    args = parser.parse_args()
    routes = measure(Path(args.next_dir))
    budget_path = Path(args.budget)

    if args.update:
        budget = {
            "_hinweis": "Erzeugt mit scripts/check-bundle-budget.py --update (Messwert + 10 % Reserve, KB; rohes CSS höchstens 400 = Abnahme-Grenze). Anheben nur begründet im Commit.",
            "routes": {route: _budget_for(values) for route, values in sorted(routes.items())},
        }
        budget_path.write_text(json.dumps(budget, ensure_ascii=False, indent=2) + "\n")
        print(f"Budget geschrieben: {budget_path} ({len(routes)} Routen)")
        return 0

    budget = json.loads(budget_path.read_text())["routes"]
    problems: list[str] = []
    rows: list[str] = []
    for route, values in sorted(routes.items()):
        limits = budget.get(route)
        if limits is None:
            problems.append(f"{route}: kein Budget (neue Route? scripts/check-bundle-budget.py --update)")
            continue
        for key, value in values.items():
            limit = limits.get(key)
            if key == "css_raw_kb":
                limit = min(limit if limit is not None else MAX_CSS_RAW_KB, MAX_CSS_RAW_KB)
            if limit is not None and value > limit:
                problems.append(f"{route}: {key} {value} KB > Budget {limit} KB")
        rows.append(f"| `{route}` | {values['js_gzip_kb']} / {limits.get('js_gzip_kb')} | {values['css_gzip_kb']} / {limits.get('css_gzip_kb')} | {values['css_raw_kb']} / {limits.get('css_raw_kb')} |")
    gone = sorted(set(budget) - set(routes))

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## Bundle-Budget (gzip KB, Ist / Budget)\n\n| Route | JS | CSS | CSS roh |\n|---|---|---|---|\n")
            handle.write("\n".join(rows) + "\n")
            if problems:
                handle.write("\n**Über dem Budget:**\n\n" + "\n".join(f"- {problem}" for problem in problems) + "\n")
    heaviest = sorted(routes.items(), key=lambda item: item[1]["js_gzip_kb"], reverse=True)[:5]
    print("Schwerste Routen (JS gzip KB): " + ", ".join(f"{route} {values['js_gzip_kb']}" for route, values in heaviest))
    if gone:
        print("Hinweis: Budget für nicht mehr vorhandene Routen: " + ", ".join(gone))
    if problems:
        print("Bundle-Budget überschritten:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"Bundle-Budget: ok ({len(routes)} Routen)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
