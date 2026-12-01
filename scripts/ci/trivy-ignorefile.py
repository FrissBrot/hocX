#!/usr/bin/env python3
"""Trivy-Ausnahmen prüfen und als Ignore-Datei ausgeben (Security-Audit M4/G-04).

    trivy-ignorefile.py --service <name> --output <datei.yaml>
    trivy-ignorefile.py --check

Quelle ist .github/trivy-allowlist.json (analog .github/npm-audit-allowlist.json). Jeder Eintrag
braucht id, reason und until (ISO-Datum, höchstens MAX_DAYS in der Zukunft). Abgelaufene Einträge
landen nicht in der Ignore-Datei - der Fund sperrt dann wieder - und werden gemeldet. Die Ausgabe ist
JSON, das Trivy als YAML-Ignore-Datei liest (`--ignorefile`, Felder statement/expired_at).
Ohne Ausgabe (`--check`) prüft das Skript nur den Aufbau der Liste.
"""

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = ROOT / ".github" / "trivy-allowlist.json"
MAX_DAYS = 90


def load(today: date) -> tuple[list[dict], list[str], list[str]]:
    data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    active: list[dict] = []
    expired: list[str] = []
    errors: list[str] = []
    for index, item in enumerate(data.get("vulnerabilities", [])):
        label = item.get("id") or f"Eintrag {index + 1}"
        if not str(item.get("id") or "").strip():
            errors.append(f"{label}: id fehlt")
        if len(str(item.get("reason") or "").strip()) < 20:
            errors.append(f"{label}: reason fehlt oder ist zu kurz (Begründung Pflicht)")
        try:
            until = date.fromisoformat(str(item.get("until")))
        except ValueError:
            errors.append(f"{label}: until fehlt oder ist kein ISO-Datum")
            continue
        if until > today + timedelta(days=MAX_DAYS):
            errors.append(f"{label}: until {until} liegt mehr als {MAX_DAYS} Tage in der Zukunft")
        if until < today:
            expired.append(f"{label} - Ausnahme abgelaufen am {until}")
            continue
        active.append(item)
    return active, expired, errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", help="Dienst (Matrix-Name), für Einträge mit services")
    parser.add_argument("--output", type=Path, help="Ziel der Trivy-Ignore-Datei (.yaml)")
    parser.add_argument("--check", action="store_true", help="nur Aufbau prüfen")
    args = parser.parse_args()

    active, expired, errors = load(date.today())
    for message in expired:
        print(f"Hinweis: {message}")
    if errors:
        for message in errors:
            print(f"Fehler: {message}", file=sys.stderr)
        return 1
    if args.check or not args.output:
        print(f"Trivy-Ausnahmen: ok ({len(active)} aktiv)")
        return 0

    entries = []
    for item in active:
        services = item.get("services")
        if services and args.service not in services:
            continue
        entry = {
            "id": item["id"],
            "statement": item["reason"].strip(),
            "expired_at": item["until"],
        }
        entries.append(entry)
        print(f"Ausnahme aktiv: {item['id']} bis {item['until']} - {item['reason'].strip()}")
    args.output.write_text(json.dumps({"vulnerabilities": entries}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
