#!/usr/bin/env python3
"""Prüft die Alembic-Kette ohne Datenbank: genau ein Head, linear, Dateiname = revision.

    python3 scripts/check-migration-chain.py

Läuft im CI-Job migration-check (vor ``alembic upgrade head``) und im Pre-Commit-Umfeld. Bei einem
Fund: Exit 1 mit Liste. Neue Migration immer per ``python3 scripts/new-migration.py <slug>`` anlegen.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import migration_chain as mc  # noqa: E402


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    chain = mc.read_chain(root)
    found = mc.problems(chain)
    if found:
        print("Migrationskette fehlerhaft:", file=sys.stderr)
        for line in found:
            print(f"  - {line}", file=sys.stderr)
        return 1
    print(f"Migrationskette: ok ({len(chain)} Migrationen, Head {mc.heads(chain)[0]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
