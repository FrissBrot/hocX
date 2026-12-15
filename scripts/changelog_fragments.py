"""Changelog-Fragmente (changelog.d/<slug>.md) lesen und prüfen.

Gemeinsame Logik für scripts/changelog-assemble.py und die Leser des [Unveröffentlicht]-Stands
(sync-website-content.py, release_notes.py). Format: changelog.d/README.md.
"""

import re
from dataclasses import dataclass
from pathlib import Path

FRAGMENT_DIR = "changelog.d"
# Feste Reihenfolge der Rubriken im veröffentlichten Abschnitt
RUBRIKEN = ("Wichtig beim Update", "Neu", "Geändert", "Entfernt", "Behoben", "Sicherheit")
_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
_HEADING = re.compile(r"\A#{3}\s+(.+?)\s*\n(.*)\Z", re.S)


@dataclass(frozen=True)
class Fragment:
    slug: str
    rubrik: str | None
    body: str


def fragment_paths(root: Path) -> list[Path]:
    folder = root / FRAGMENT_DIR
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("*.md") if path.name.lower() != "readme.md")


def parse_fragment(path: Path) -> Fragment:
    return parse_text(path.stem, path.read_text(encoding="utf-8"))


def parse_text(slug: str, text: str) -> Fragment:
    text = text.strip("﻿")
    rubrik: str | None = None
    body = text
    front = _FRONTMATTER.match(text)
    if front:
        for line in front.group(1).splitlines():
            key, _, value = line.partition(":")
            if key.strip().lower() == "rubrik":
                rubrik = value.strip()
        body = front.group(2)
    else:
        heading = _HEADING.match(text.lstrip())
        if heading:
            rubrik, body = heading.group(1).strip(), heading.group(2)
    return Fragment(slug, rubrik, body.strip())


def load_fragments(root: Path) -> list[Fragment]:
    return [parse_fragment(path) for path in fragment_paths(root)]


def validate(fragments: list[Fragment]) -> list[str]:
    errors = []
    for fragment in fragments:
        where = f"{FRAGMENT_DIR}/{fragment.slug}.md"
        if fragment.rubrik not in RUBRIKEN:
            errors.append(f"{where}: Rubrik «{fragment.rubrik}» ungültig (erlaubt: {', '.join(RUBRIKEN)})")
        if not fragment.body:
            errors.append(f"{where}: Eintrag ist leer")
    return errors


def assemble(fragments: list[Fragment]) -> str:
    """Rubriken in fester Reihenfolge mit den Einträgen (je Fragment ein Block, Dateiname-Reihenfolge)."""
    parts = []
    for rubrik in RUBRIKEN:
        bodies = [fragment.body for fragment in fragments if fragment.rubrik == rubrik]
        if bodies:
            parts.append(f"### {rubrik}\n\n" + "\n\n".join(bodies))
    return "\n\n".join(parts)


def unreleased_text(root: Path) -> str:
    """Zusammengesetzter [Unveröffentlicht]-Inhalt (leer, wenn keine Fragmente)."""
    return assemble(load_fragments(root))
