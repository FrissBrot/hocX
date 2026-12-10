#!/usr/bin/env python3
"""Öffentliche Roadmap der Website (/roadmap) prüfen und für das Frontend erzeugen.

Quelle: ``website/content/roadmap.json`` - Punkte je Spalte («now» = jetzt in Arbeit, «next» = als
Nächstes, «later» = später) mit Bereich, Symbol und Texten in allen Sprachen aus ``i18n/locales.json``.
«Kürzlich erschienen» liest die Seite aus ``website/content/<x.y.0>.json`` (scripts/sync-website-content.py).

Regeln (Plan 1.14 C, «Transparenz ohne Risiko»):
- Sichtbare Texte ohne Versionen, Jahreszahlen oder Daten, ohne Sicherheitsdetails und ohne Interna
  (Pfade, Hosts, Register, Pull-Requests). Sicherheit erscheint auf der Roadmap nur als allgemeiner
  Satz mit Link auf die Sicherheitsseite (fest im Seitenaufbau, nicht in dieser Datei).
- «now» braucht ``target_version`` (x.y, bleibt intern) und ``progress``; «next»/«later» haben beides nicht.
- Ist ``target_version`` im ``CHANGELOG.md`` veröffentlicht, fällt der Punkt automatisch aus «Jetzt»
  (die Neuerung steht dann unter «Kürzlich erschienen»); die Prüfung erinnert daran, ihn aus der
  Datei zu entfernen (Hinweis, kein Fehler).
- ``published``: false = Entwurf; die Seite ist dann nur ausserhalb der Produktion sichtbar (Freigabe
  durch den Nutzer vor der Veröffentlichung).

Ziel: ``frontend/lib/website/roadmap.generated.json`` (ohne ``target_version``). Nie von Hand bearbeiten.

Aufruf:
  python3 scripts/sync-roadmap.py                  # prüfen und Datei schreiben
  python3 scripts/sync-roadmap.py --check          # CI/Pre-Commit: nur prüfen
  python3 scripts/sync-roadmap.py --check --root D # anderen Stand prüfen
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SOURCE = "website/content/roadmap.json"
OUTPUT = "frontend/lib/website/roadmap.generated.json"
COLUMNS = ("now", "next", "later")
AREAS = ("sitzungen", "aufgaben", "abgaben", "mitglieder", "finanzen", "konto")
PROGRESS = ("design", "development", "testing")
# Symbole aus frontend/components/website/website-icon.tsx (Auswahl für die Roadmap)
ICONS = ("doc", "todo", "cal", "cash", "users", "list", "search", "key", "check", "spark", "download", "photo", "server", "lang", "lock")
_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TARGET = re.compile(r"^(\d+)\.(\d+)$")
_UPDATED = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")
_RELEASED = re.compile(r"(?m)^## \[(\d+)\.(\d+)\.(\d+)\]")
_MAX_TITLE = 80
_MAX_TEXT = 220
_FORBIDDEN = (
    (re.compile(r"(?<![\w.])v?\d+\.\d+(?:\.\d+)?(?![\w.])"), "Versionsnummer"),
    (re.compile(r"\b(?:19|20)\d{2}\b|\b\d{1,2}\.\d{1,2}\.(?:\d{2,4})?(?!\d)"), "Jahr oder Datum"),
    (re.compile(r"sicherheitsl[üu]cke|schwachstelle|l[üu]cke\b|exploit|\bcve\b|angriff|vulnerab|faille|falla|attacco|attaque|attack", re.I), "Sicherheitsdetail"),
    (re.compile(r"REGISTER\.md|\bPR\b|#\d+|(?i:\baudit\b|github|pull.?request|localhost|\.ziti\b|\.internal\b)|[\w-]+/[\w./-]+\.\w+"), "interne Angabe"),
)

Version = tuple[int, int]


def _localized(value: object, locales: list[str], where: str, limit: int, errors: list[str]) -> dict[str, str]:
    if not isinstance(value, dict):
        errors.append(f"{where}: Texte je Sprache fehlen ({', '.join(locales)})")
        return {}
    result: dict[str, str] = {}
    for locale in locales:
        text = value.get(locale)
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{where}: Text für «{locale}» fehlt")
            continue
        if len(text) > limit:
            errors.append(f"{where}: Text für «{locale}» länger als {limit} Zeichen")
        if "[[" in text or "TODO" in text:
            errors.append(f"{where}: Platzhalter im Text für «{locale}»")
        for pattern, label in _FORBIDDEN:
            if pattern.search(text):
                errors.append(f"{where}: {label} im Text für «{locale}» (Roadmap ohne Versionen, Termine, Sicherheitsdetails und Interna)")
        result[locale] = text.strip()
    unknown = sorted(set(value) - set(locales))
    if unknown:
        errors.append(f"{where}: unbekannte Sprache(n) {', '.join(unknown)}")
    return result


def released_feature_versions(changelog: str) -> set[Version]:
    return {(int(a), int(b)) for a, b, _ in _RELEASED.findall(changelog)}


def build(root: Path) -> tuple[dict, list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    locales = list(json.loads((root / "i18n/locales.json").read_text(encoding="utf-8"))["locales"])
    released = released_feature_versions((root / "CHANGELOG.md").read_text(encoding="utf-8"))
    try:
        data = json.loads((root / SOURCE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"{SOURCE}: nicht lesbar ({exc})"], []

    if not isinstance(data.get("published"), bool):
        errors.append(f"{SOURCE}: «published» (true/false) fehlt")
    if not _UPDATED.fullmatch(str(data.get("updated", ""))):
        errors.append(f"{SOURCE}: «updated» (JJJJ-MM) fehlt")
    if not _EMAIL.fullmatch(str(data.get("contact_email", ""))):
        errors.append(f"{SOURCE}: «contact_email» fehlt oder ist ungültig")

    columns: dict[str, list[dict]] = {column: [] for column in COLUMNS}
    seen: set[str] = set()
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        errors.append(f"{SOURCE}: «items» ist leer")
        raw_items = []
    for index, item in enumerate(raw_items):
        iid = item.get("id") if isinstance(item, dict) else None
        where = f"{SOURCE} › {iid or f'items[{index}]'}"
        if not isinstance(iid, str) or not _ID.fullmatch(iid):
            errors.append(f"{where}: «id» fehlt oder ist ungültig (klein-mit-bindestrich)")
            continue
        if iid in seen:
            errors.append(f"{where}: «id» doppelt")
        seen.add(iid)
        column, area, icon = item.get("column"), item.get("area"), item.get("icon")
        if column not in COLUMNS:
            errors.append(f"{where}: «column» muss eines von {', '.join(COLUMNS)} sein")
            continue
        if area not in AREAS:
            errors.append(f"{where}: «area» muss eines von {', '.join(AREAS)} sein")
        if icon not in ICONS:
            errors.append(f"{where}: «icon» muss eines von {', '.join(ICONS)} sein")
        out = {
            "id": iid,
            "area": area,
            "icon": icon,
            "title": _localized(item.get("title"), locales, f"{where} › title", _MAX_TITLE, errors),
            "text": _localized(item.get("text"), locales, f"{where} › text", _MAX_TEXT, errors),
        }
        if column == "now":
            match = _TARGET.fullmatch(str(item.get("target_version", "")))
            if not match:
                errors.append(f"{where}: «now» braucht «target_version» (x.y, intern)")
                continue
            if item.get("progress") not in PROGRESS:
                errors.append(f"{where}: «now» braucht «progress» ({', '.join(PROGRESS)})")
            out["progress"] = item.get("progress")
            if (int(match.group(1)), int(match.group(2))) in released:
                notes.append(f"{iid}: {match.group(0)} ist erschienen - fällt automatisch aus «Jetzt»; Punkt aus {SOURCE} entfernen")
                continue
        else:
            for key in ("target_version", "progress"):
                if key in item:
                    errors.append(f"{where}: «{key}» nur in der Spalte «now»")
        columns[column].append(out)

    generated = {
        "_hinweis": f"Generiert von scripts/sync-roadmap.py aus {SOURCE} und CHANGELOG.md - nicht von Hand bearbeiten.",
        "published": data.get("published") is True,
        "updated": data.get("updated"),
        "contact_email": data.get("contact_email"),
        "areas": list(AREAS),
        "columns": columns,
    }
    return generated, errors, notes


def render(generated: dict) -> str:
    return json.dumps(generated, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="nur prüfen, nichts schreiben")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    root: Path = args.root
    generated, errors, notes = build(root)
    for note in notes:
        print(f"Roadmap – Hinweis: {note}")
    output = root / OUTPUT
    if args.check and not errors:
        current = output.read_text(encoding="utf-8") if output.exists() else None
        if current != render(generated):
            errors.append(f"{OUTPUT} ist nicht aktuell: python3 scripts/sync-roadmap.py ausführen")
    if errors:
        for error in errors:
            print(f"Roadmap: {error}", file=sys.stderr)
        return 1
    if not args.check:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(render(generated), encoding="utf-8")
    counts = ", ".join(f"{len(items)} {column}" for column, items in generated["columns"].items())
    print(f"Roadmap: ok ({counts}{', veröffentlicht' if generated['published'] else ', Entwurf'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
