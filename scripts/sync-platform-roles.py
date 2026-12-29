#!/usr/bin/env python3
"""Rollen und Rechte der Plattform-Admins fürs Frontend (hocX 1.20, RBAC Phase 1 Paket RB2).

Quelle: backend/app/core/platform_admin_catalog.py (reine Daten: PERMISSIONS, ROLES, ROLE_ORDER).
Erzeugt frontend/lib/admin/platform-roles.generated.ts - nur Benutzerführung (Rollenwahl, Tests der
Navigation); durchgesetzt wird im Backend. ``--check``: nur prüfen (CI über regen-all.sh).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "backend/app/core/platform_admin_catalog.py"
TARGET = ROOT / "frontend/lib/admin/platform-roles.generated.ts"


def render() -> str:
    spec = importlib.util.spec_from_file_location("platform_admin_catalog", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    roles = {role: sorted(module.ROLES[role]) for role in module.ROLE_ORDER}
    lines = [
        "// GENERIERT von scripts/sync-platform-roles.py aus backend/app/core/platform_admin_catalog.py - nicht von Hand ändern.",
        "// Nur Benutzerführung (Rollenwahl, Tests); jede Admin-Route prüft ihr Recht im Backend.",
        "",
        f"export const PLATFORM_PERMISSIONS = {json.dumps(sorted(module.PERMISSIONS), ensure_ascii=False, indent=2)} as const;",
        "",
        f"export const PLATFORM_ROLE_ORDER = {json.dumps(list(module.ROLE_ORDER))} as const;",
        "",
        f"export const PLATFORM_ROLE_PERMISSIONS: Record<(typeof PLATFORM_ROLE_ORDER)[number], readonly string[]> = {json.dumps(roles, ensure_ascii=False, indent=2)};",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render()
    if args.check:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != content:
            print("Plattform-Rollen: frontend/lib/admin/platform-roles.generated.ts veraltet (python3 scripts/sync-platform-roles.py)")
            return 1
        print("Plattform-Rollen: ok")
        return 0
    TARGET.write_text(content, encoding="utf-8")
    print(f"geschrieben: {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
