#!/usr/bin/env python3
"""Findet unausgefüllte Platzhalter («[[BITTE ERGÄNZEN: …]]») in den Rechtstexten.

Datenschutz-Audit 2026-11-28, LEG-001: /privacy und /terms werden mit dem Image ausgeliefert; ein
Platzhalter in ``frontend/messages/<locale>/legal.json`` erscheint also sichtbar auf der Website.

Geprüft werden
- ``frontend/messages/*/legal.json`` (Datenschutzerklärung, Nutzungsbedingungen, weitere Rechtsseiten),
- ``abgabebox-frontend/messages/*/*.json`` (Datenschutzhinweis der öffentlichen Upload-Seite).

Aufruf:
  python3 scripts/check-legal-placeholders.py            # CI: nur Warnung, Exit 0
  python3 scripts/check-legal-placeholders.py --release  # Release: Exit 1 bei Platzhaltern

Schalter: solange ``i18n/legal-placeholders-allowed`` existiert, warnt auch ``--release`` nur (der
Betreiber füllt die Texte noch). Die Datei wird entfernt, sobald die Texte gefüllt sind - ab dann
sperrt jeder Platzhalter den Release.

``--root <Verzeichnis>`` prüft einen anderen Stand als das Arbeitsverzeichnis (release.yml entpackt
dort die Dateien des getesteten Commits).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

MARKER = "[["
PLACEHOLDER_RE = re.compile(r"\[\[(.*?)\]\]", re.DOTALL)
ALLOW_FILE = "i18n/legal-placeholders-allowed"
# (Verzeichnis der Übersetzungen, Dateimuster je Locale)
SOURCES: tuple[tuple[str, str], ...] = (
    ("frontend/messages", "legal.json"),
    ("abgabebox-frontend/messages", "*.json"),
)


class Finding(NamedTuple):
    file: str
    key: str
    placeholder: str


def _walk(value: object, path: str):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _walk(child, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, f"{path}[{index}]")
    elif isinstance(value, str) and MARKER in value:
        yield path, value


def legal_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for directory, pattern in SOURCES:
        base = root / directory
        if not base.is_dir():
            continue
        for locale_dir in sorted(path for path in base.iterdir() if path.is_dir()):
            files.extend(sorted(locale_dir.glob(pattern)))
    return files


def find_placeholders(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in legal_files(root):
        relative = path.relative_to(root).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            # Eine unlesbare Rechtstext-Datei ist nie «ohne Platzhalter»
            findings.append(Finding(relative, "<datei>", f"nicht lesbar: {exc}"))
            continue
        for key, text in _walk(data, ""):
            matches = PLACEHOLDER_RE.findall(text) or [text[text.index(MARKER):][:80]]
            for match in matches:
                findings.append(Finding(relative, key, " ".join(match.split())))
    return findings


def allowed(root: Path) -> bool:
    return (root / ALLOW_FILE).is_file()


def _annotate(level: str, finding: Finding) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        message = f"Platzhalter in {finding.key}: {finding.placeholder}".replace("%", "%25").replace("\n", "%0A")
        print(f"::{level} file={finding.file}::{message}")


def run(root: Path, *, release: bool, out=sys.stdout) -> int:
    findings = find_placeholders(root)
    if not findings:
        print("Rechtstext-Platzhalter: ok (keine Platzhalter)", file=out)
        return 0
    blocking = release and not allowed(root)
    level = "error" if blocking else "warning"
    by_file: dict[str, list[Finding]] = {}
    for finding in findings:
        by_file.setdefault(finding.file, []).append(finding)
    for file, items in by_file.items():
        print(f"{file}: {len(items)} Platzhalter", file=out)
        for item in items:
            print(f"  {item.key}: [[{item.placeholder}]]", file=out)
            _annotate(level, item)
    total = f"{len(findings)} Platzhalter in {len(by_file)} Datei(en)"
    if blocking:
        print(f"Rechtstext-Platzhalter: FEHLER - {total}. Ein Release mit sichtbaren Platzhaltern ist gesperrt (LEG-001).", file=out)
        return 1
    if release:
        print(
            f"Rechtstext-Platzhalter: WARNUNG - {total}. Der Release läuft nur, weil {ALLOW_FILE} existiert; "
            "Datei entfernen, sobald die Texte gefüllt sind.",
            file=out,
        )
    else:
        print(f"Rechtstext-Platzhalter: WARNUNG - {total} (im Release gesperrt, sobald {ALLOW_FILE} entfernt ist).", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--release", action="store_true", help="Platzhalter sperren (Exit 1), ausser der Schalter ist gesetzt")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="Wurzel des zu prüfenden Stands")
    args = parser.parse_args(argv)
    return run(args.root, release=args.release)


if __name__ == "__main__":
    sys.exit(main())
