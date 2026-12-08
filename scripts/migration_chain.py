"""Alembic-Kette lesen (ohne Datenbank, ohne Backend-Abhängigkeiten).

Gemeinsam für scripts/new-migration.py und scripts/check-migration-chain.py. Liest ``revision`` und
``down_revision`` aus backend/alembic/versions/*.py per Regex (die Dateien sind einfache Module).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

VERSIONS = "backend/alembic/versions"
_REV = re.compile(r'(?m)^revision(?:\s*:\s*[^=\n]+)?\s*=\s*["\']([^"\']+)["\']')
_DOWN = re.compile(r'(?m)^down_revision(?:\s*:\s*[^=\n]+)?\s*=\s*(.+?)\s*$')
MAX_REVISION_LENGTH = 32  # alembic_version.version_num ist VARCHAR(32)
# Die frühe Historie (bis 0125) enthält Verzweigungen, Merge-Migrationen und einen abweichenden Dateinamen;
# sie ist ausgerollt und bleibt unverändert. Linearität und Dateiname gelten ab der Nummer danach.
LEGACY_UNTIL = 125


def number(revision: str | None) -> int:
    match = re.match(r"(\d+)_", revision or "")
    return int(match.group(1)) if match else 0


@dataclass(frozen=True)
class Migration:
    file: str
    revision: str | None
    down: tuple[str, ...]  # leer = Wurzel


def parse_text(file: str, text: str) -> Migration:
    rev = _REV.search(text)
    down_match = _DOWN.search(text)
    down: tuple[str, ...] = ()
    if down_match:
        down = tuple(re.findall(r'["\']([^"\']+)["\']', down_match.group(1)))
    return Migration(file, rev.group(1) if rev else None, down)


def read_chain(root: Path) -> list[Migration]:
    folder = root / VERSIONS
    return [parse_text(path.name, path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.py")) if path.name != "__init__.py"]


def heads(chain: list[Migration]) -> list[str]:
    parents = {parent for migration in chain for parent in migration.down}
    return sorted(m.revision for m in chain if m.revision and m.revision not in parents)


def next_number(chain: list[Migration]) -> int:
    """Nächste Nummer in 10er-Schritten über der höchsten vorhandenen (0850 -> 0860)."""
    numbers = [int(m.group(1)) for migration in chain if migration.revision and (m := re.match(r"(\d+)_", migration.revision))]
    return (max(numbers) // 10 + 1) * 10


def problems(chain: list[Migration]) -> list[str]:
    found: list[str] = []
    seen: dict[str, str] = {}
    for migration in chain:
        if not migration.revision:
            found.append(f"{migration.file}: keine revision gefunden")
            continue
        legacy = number(migration.revision) <= LEGACY_UNTIL
        if migration.file != f"{migration.revision}.py" and not legacy:
            found.append(f"{migration.file}: Dateiname muss der revision entsprechen ({migration.revision}.py)")
        if len(migration.revision) > MAX_REVISION_LENGTH:
            found.append(f"{migration.file}: revision länger als {MAX_REVISION_LENGTH} Zeichen (alembic_version.version_num)")
        if migration.revision in seen:
            found.append(f"{migration.file}: revision {migration.revision} doppelt (auch in {seen[migration.revision]})")
        seen[migration.revision] = migration.file
        if len(migration.down) > 1 and not legacy:
            found.append(f"{migration.file}: Merge-Migration (down_revision {migration.down}) - die Kette muss linear sein")
    roots = [m.file for m in chain if m.revision and not m.down]
    if len(roots) != 1:
        found.append(f"genau eine Wurzel erwartet, gefunden: {roots}")
    children: dict[str, list[str]] = {}
    for migration in chain:
        for parent in migration.down:
            if parent not in seen:
                found.append(f"{migration.file}: down_revision {parent} existiert nicht")
            children.setdefault(parent, []).append(migration.file)
    for parent, files in sorted(children.items()):
        if len(files) > 1 and number(parent) > LEGACY_UNTIL:
            found.append(f"Verzweigung nach {parent}: {', '.join(files)} (parallele Migrationen - eine auf den neuen Head umhängen)")
    head_list = heads(chain)
    if len(head_list) != 1:
        found.append(f"genau ein Head erwartet, gefunden: {head_list}")
    return found
