#!/usr/bin/env python3
"""Sammeljobs der CI (backend-tests, e2e-tests): prüft, dass die Shards zusammen genau die ganze
Suite ergeben - kein Test verloren, keiner doppelt.

  python3 scripts/ci/check_shards.py <anzahl-shards> <verzeichnis> [--junit]

<verzeichnis> enthält je Shard eine shard-report*.json mit {"shard", "shards", "total", "selected"}
(Backend: tests/_sharding.py, E2E: Schritt «Shard-Bericht» in ci.yml). Geprüft wird:
- jeder Shard 1..n hat genau einen Bericht, alle mit derselben Shard-Zahl und demselben Total,
- Summe selected == total.
Mit --junit zusätzlich: Anzahl <testcase> aller JUnit-Dateien (*.xml) == total (jeder ausgewählte
Test hat tatsächlich ein Ergebnis, auch übersprungene).
Schreibt eine Zusammenfassung nach $GITHUB_STEP_SUMMARY, falls gesetzt. Nur Standardbibliothek.
"""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    expected = int(argv[0])
    directory = Path(argv[1])
    check_junit = "--junit" in argv[2:]
    errors: list[str] = []

    reports = [json.loads(p.read_text()) for p in sorted(directory.rglob("shard-report*.json"))]
    by_shard: dict[int, dict] = {}
    for report in reports:
        if report["shard"] in by_shard:
            errors.append(f"Shard {report['shard']} hat mehrere Berichte")
        by_shard[report["shard"]] = report
    missing = sorted(set(range(1, expected + 1)) - set(by_shard))
    if missing:
        errors.append(f"Bericht fehlt für Shard {', '.join(map(str, missing))}")
    if {r["shards"] for r in reports} - {expected}:
        errors.append(f"Shard-Zahl in den Berichten {sorted({r['shards'] for r in reports})} statt {expected}")
    totals = {r["total"] for r in reports}
    if len(totals) > 1:
        errors.append(f"Shards sahen unterschiedlich viele Tests: {sorted(totals)}")
    total = max(totals) if totals else 0
    selected = sum(r["selected"] for r in reports)
    if selected != total:
        errors.append(f"Summe der Shards {selected} != Gesamtzahl {total}")

    lines = ["| Shard | Tests |", "|---|---|"] + [f"| {k} | {by_shard[k]['selected']} |" for k in sorted(by_shard)]
    lines.append(f"| **Summe** | **{selected}** von {total} |")

    if check_junit:
        cases = 0
        for path in sorted(directory.rglob("*.xml")):
            cases += sum(1 for _ in ET.parse(path).getroot().iter("testcase"))  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse -- liest nur JUnit-Dateien aus dem eigenen Testlauf
        lines.append(f"\nJUnit-Ergebnisse: {cases}")
        if cases != total:
            errors.append(f"JUnit enthält {cases} Testergebnisse, erwartet {total}")

    summary = "\n".join(lines)
    print(summary)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as handle:
            handle.write(summary + "\n" + "".join(f"\n- FEHLER: {e}" for e in errors) + "\n")
    for error in errors:
        print(f"::error::{error}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
