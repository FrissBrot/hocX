#!/usr/bin/env python3
"""Erwartungsliste der Notfallmappe (Admin-Konsole › Backups › Notfallmappe) aus den Deploy-Skripten.

    python3 scripts/sync-recovery-kit-catalog.py            # generieren
    python3 scripts/sync-recovery-kit-catalog.py --check    # nur prüfen (Exit 1 bei Abweichung), für CI

Quelle sind die Skripte, die eine Installation tatsächlich ausmachen:
- ``scripts/lib/env.sh``: Allowlist der ``.env``-Schlüssel (``is_allowed_env_key``) und entfernte
  Schlüssel (``ENV_RETIRED_KEYS``),
- ``scripts/deploy.sh``: Secret-Dateien unter ``.secrets/`` (``write_secret_file``/``copy_secret_file``).

Das Backend hat die Skripte nicht im Image; es bekommt die Liste als generiertes Modul
``backend/app/core/recovery_kit_generated.py`` und baut daraus das Skript der Notfallmappe. Ein neuer
Schlüssel in der Allowlist ohne Sync lässt CI/Pre-Commit scheitern (``--check``); einer ohne
Beschreibung im Katalog (``backend/app/services/recovery_kit/catalog.py``) den Backend-Test
``tests/test_recovery_kit.py``.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_SH = ROOT / "scripts/lib/env.sh"
DEPLOY_SH = ROOT / "scripts/deploy.sh"
TARGET = ROOT / "backend/app/core/recovery_kit_generated.py"

KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
SECRET_FILE = re.compile(r'^\s*(write|copy)_secret_file\s+"\$secrets_dir"\s+([a-z0-9_]+)\s+"\$\{?([A-Z][A-Z0-9_]*)')


def allowed_keys(text: str) -> list[str]:
    match = re.search(r"^is_allowed_env_key\(\)\s*\{\s*case \"\$1\" in\s*(.*?)\)\s*\n\s*return 0", text, re.S | re.M)
    if not match:
        raise SystemExit("scripts/lib/env.sh: is_allowed_env_key nicht gefunden")
    keys = [part.strip() for part in match.group(1).replace("\\\n", "").split("|")]
    keys = [key for key in keys if key]
    bad = [key for key in keys if not KEY.match(key)]
    if bad:
        raise SystemExit(f"scripts/lib/env.sh: unerwartete Allowlist-Einträge {bad}")
    if len(set(keys)) != len(keys):
        raise SystemExit("scripts/lib/env.sh: doppelte Allowlist-Einträge")
    return sorted(keys)


def retired_keys(text: str) -> list[str]:
    match = re.search(r"^ENV_RETIRED_KEYS=\((.*?)\)", text, re.S | re.M)
    if not match:
        raise SystemExit("scripts/lib/env.sh: ENV_RETIRED_KEYS nicht gefunden")
    return sorted(match.group(1).split())


def secret_files(text: str, keys: list[str]) -> list[tuple[str, str, str]]:
    block = re.search(r"^write_secret_files\(\)\s*\{(.*?)^\}", text, re.S | re.M)
    if not block:
        raise SystemExit("scripts/deploy.sh: write_secret_files nicht gefunden")
    body = block.group(1)
    # Backup-Dateien stehen in einer eigenen Funktion (testbar, scripts/tests/test_recovery_kit.sh)
    backup = re.search(r"^write_backup_secret_files\(\)\s*\{(.*?)^\}", text, re.S | re.M)
    if "write_backup_secret_files" in body:
        if not backup:
            raise SystemExit("scripts/deploy.sh: write_backup_secret_files nicht gefunden")
        body += backup.group(1)
    result: list[tuple[str, str, str]] = []
    for line in body.splitlines():
        found = SECRET_FILE.match(line)
        if not found:
            continue
        kind, name, key = found.groups()
        if key not in keys:
            raise SystemExit(f"scripts/deploy.sh: Secret-Datei {name} liest {key}, der nicht in der Allowlist steht")
        result.append((name, "file" if kind == "copy" else "env", key))
    if not result:
        raise SystemExit("scripts/deploy.sh: keine Secret-Dateien gefunden")
    return result


def render() -> str:
    env_text = ENV_SH.read_text(encoding="utf-8")
    keys = allowed_keys(env_text)
    retired = retired_keys(env_text)
    files = secret_files(DEPLOY_SH.read_text(encoding="utf-8"), keys)
    lines = [
        '"""GENERIERT - nicht von Hand ändern. Quelle: scripts/lib/env.sh und scripts/deploy.sh.',
        "",
        "Neu erzeugen: python3 scripts/sync-recovery-kit-catalog.py",
        '"""',
        "",
        "# Erlaubte Schlüssel der .env (scripts/lib/env.sh::is_allowed_env_key)",
        "ENV_KEYS: tuple[str, ...] = (",
        *[f'    "{key}",' for key in keys],
        ")",
        "",
        "# Entfernte Schlüssel (ENV_RETIRED_KEYS): stehen sie noch in einer .env, ignoriert die Mappe sie",
        "RETIRED_ENV_KEYS: tuple[str, ...] = (",
        *[f'    "{key}",' for key in retired],
        ")",
        "",
        "# Secret-Dateien unter .secrets/ (scripts/deploy.sh::write_secret_files):",
        "# (Dateiname, Herkunft env = Wert des Schlüssels | file = Kopie der Datei, deren Pfad der Schlüssel nennt, Schlüssel)",
        "SECRET_FILES: tuple[tuple[str, str, str], ...] = (",
        *[f'    ("{name}", "{kind}", "{key}"),' for name, kind, key in files],
        ")",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    content = render()
    if "--check" in sys.argv[1:]:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != content:
            print(f"{TARGET.relative_to(ROOT)} ist veraltet - python3 scripts/sync-recovery-kit-catalog.py ausführen.", file=sys.stderr)
            return 1
        print("Notfallmappe-Katalog: ok")
        return 0
    TARGET.write_text(content, encoding="utf-8")
    print(f"geschrieben: {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
