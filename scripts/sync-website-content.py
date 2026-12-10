#!/usr/bin/env python3
"""Versionierte Website-Inhalte («Neu in hocX x.y», Release Notes der Website) prüfen und für das
Frontend erzeugen.

Quelle: ``website/content/<x.y.0>.json`` - je Feature-Version eine kundenverständliche
Zusammenfassung (Titel und kurze Punkte) in allen Sprachen aus ``i18n/locales.json``, optional mit
Verweis auf Feature-Codes aus ``permissions/features.json``. Datum und «veröffentlicht» kommen aus
``CHANGELOG.md`` (``## [x.y.z] - JJJJ-MM-TT``; ``[Unveröffentlicht]`` gilt nie als veröffentlicht).
Patch-Versionen (x.y.z mit z > 0) bringen keine Funktionen (Release-Regel) und brauchen nichts.

Ziel: ``frontend/lib/website/releases.generated.json`` (nur veröffentlichte Versionen ohne
``draft``; das Frontend-Image enthält nur ``frontend/``, darum wird die Datei eingecheckt). Nie von
Hand bearbeiten.

Aufruf:
  python3 scripts/sync-website-content.py                  # prüfen und Datei schreiben
  python3 scripts/sync-website-content.py --check          # CI/Pre-Commit/Release: nur prüfen
  python3 scripts/sync-website-content.py --check --root D # anderen Stand prüfen (release.yml)

Fehler (Exit 1):
- eine veröffentlichte x.y.0 ab ``since`` (``website/content/config.json``) ohne Datei,
- eine veröffentlichte Version, deren Datei noch ``"draft": true`` trägt,
- eine Datei ohne ``draft`` für eine Version, die (noch) nicht veröffentlicht ist,
- fehlende/leere Texte in einer Sprache, unbekannte Feature-Codes, Dateiname ≠ ``version``,
- die erzeugte Datei ist nicht aktuell (``--check``).
Hinweis (Exit 0): ``[Unveröffentlicht]`` hat Einträge unter «Neu», aber für die nächste x.y.0
gibt es noch keinen Entwurf.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changelog_fragments import load_fragments  # noqa: E402

CONTENT_DIR = "website/content"
CONFIG_FILE = f"{CONTENT_DIR}/config.json"
OUTPUT = "frontend/lib/website/releases.generated.json"
# Keine Versionsdateien: Konfiguration, Aussagen der Sicherheitsseite (check-security-claims.py), Roadmap (sync-roadmap.py)
NON_RELEASE_FILES = frozenset({"config.json", "security-claims.json", "roadmap.json"})
_VERSION_HEADING = re.compile(r"(?m)^## \[(\d+)\.(\d+)\.(\d+)\](?:\s*-\s*(\d{4}-\d{2}-\d{2}))?")
_UNRELEASED = re.compile(r"(?ms)^## \[(?:Unreleased|Unveröffentlicht)\]\s*\n(.*?)(?=^## |\Z)")
_FEATURE_VERSION = re.compile(r"^\d+\.\d+\.0$")
_MAX_TITLE = 120
_MAX_TEXT = 400

Version = tuple[int, int, int]


def _parse_version(text: str) -> Version:
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def released_versions(changelog: str) -> dict[Version, str | None]:
    """Veröffentlichte Versionen des CHANGELOG mit Datum (None, wenn keines dasteht)."""
    return {(int(a), int(b), int(c)): date for a, b, c, date in _VERSION_HEADING.findall(changelog)}


def unreleased_has_features(changelog: str, root: Path | None = None) -> bool:
    """Neue Funktionen im Unveröffentlichten: Fragmente in changelog.d/ (Rubrik Neu), sonst alter Abschnitt."""
    if root is not None and any(f.rubrik == "Neu" and re.search(r"(?m)^\s*- ", f.body) for f in load_fragments(root)):
        return True
    match = _UNRELEASED.search(changelog)
    return bool(match and re.search(r"(?m)^### Neu", match.group(1)) and re.search(r"(?m)^- ", match.group(1)))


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
        result[locale] = text.strip()
    unknown = sorted(set(value) - set(locales))
    if unknown:
        errors.append(f"{where}: unbekannte Sprache(n) {', '.join(unknown)}")
    return result


def build(root: Path) -> tuple[dict, list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    locales = list(json.loads((root / "i18n/locales.json").read_text(encoding="utf-8"))["locales"])
    features = {item["code"] for item in json.loads((root / "permissions/features.json").read_text(encoding="utf-8"))["features"]}
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    released = released_versions(changelog)
    config = json.loads((root / CONFIG_FILE).read_text(encoding="utf-8"))
    since = _parse_version(config["since"])

    entries: dict[Version, dict] = {}
    for path in sorted((root / CONTENT_DIR).glob("*.json")):
        if path.name in NON_RELEASE_FILES:
            continue
        where = f"{CONTENT_DIR}/{path.name}"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{where}: kein gültiges JSON ({exc})")
            continue
        version_text = str(data.get("version", ""))
        if not _FEATURE_VERSION.fullmatch(version_text) or path.stem != version_text:
            errors.append(f"{where}: «version» muss x.y.0 sein und dem Dateinamen entsprechen")
            continue
        version = _parse_version(version_text)
        draft = data.get("draft") is True
        if version in released and draft:
            errors.append(f"{where}: {version_text} ist im CHANGELOG veröffentlicht, die Website-Inhalte sind noch ein Entwurf («draft» entfernen)")
        if version not in released and not draft:
            errors.append(f"{where}: {version_text} ist im CHANGELOG nicht veröffentlicht - als Entwurf markieren («draft»: true)")
        title = _localized(data.get("title"), locales, f"{where} › title", _MAX_TITLE, errors)
        items = []
        raw_items = data.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            errors.append(f"{where}: «items» braucht mindestens einen Punkt")
            raw_items = []
        for index, item in enumerate(raw_items):
            item_where = f"{where} › items[{index}]"
            feature = item.get("feature")
            if feature is not None and feature not in features:
                errors.append(f"{item_where}: Feature «{feature}» gibt es in permissions/features.json nicht (mehr)")
            items.append({
                "feature": feature,
                "title": _localized(item.get("title"), locales, f"{item_where} › title", _MAX_TITLE, errors),
                "text": _localized(item.get("text"), locales, f"{item_where} › text", _MAX_TEXT, errors),
            })
        entries[version] = {"draft": draft, "title": title, "items": items}

    for version, date in sorted(released.items()):
        if version[2] != 0 or version < since:
            continue
        label = ".".join(map(str, version))
        if version not in entries:
            errors.append(f"{label} ist im CHANGELOG veröffentlicht, aber {CONTENT_DIR}/{label}.json fehlt (Website-Inhalte gehören zum Release, RUNBOOK «Release»)")
        if not date:
            errors.append(f"{label}: Datum im CHANGELOG fehlt («## [{label}] - JJJJ-MM-TT»)")

    if released and unreleased_has_features(changelog, root):
        latest = max(released)
        upcoming = (latest[0], latest[1] + 1, 0)
        if upcoming not in entries:
            notes.append(f"[Unveröffentlicht] enthält neue Funktionen: Entwurf {CONTENT_DIR}/{'.'.join(map(str, upcoming))}.json anlegen («draft»: true)")

    releases = [
        {"version": ".".join(map(str, version)), "date": released[version], "title": entry["title"], "items": entry["items"]}
        for version, entry in sorted(entries.items(), reverse=True)
        if version in released and not entry["draft"]
    ]
    generated = {
        "_hinweis": "Generiert von scripts/sync-website-content.py aus website/content/*.json und CHANGELOG.md - nicht von Hand bearbeiten.",
        "releases": releases,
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
        print(f"Hinweis: {note}")
    output = root / OUTPUT
    expected = render(generated)
    if args.check:
        current = output.read_text(encoding="utf-8") if output.exists() else None
        if current != expected:
            errors.append(f"{OUTPUT} ist nicht aktuell: python3 scripts/sync-website-content.py ausführen")
    if errors:
        for error in errors:
            print(f"Website-Inhalte: {error}", file=sys.stderr)
        return 1
    if not args.check:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(expected, encoding="utf-8")
    print("Website-Inhalte: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
