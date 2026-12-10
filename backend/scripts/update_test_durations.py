#!/usr/bin/env python3
"""Laufzeit je Testdatei aus JUnit-XML nach tests/.test_durations.json (Grundlage der CI-Shards,
tests/_sharding.py).

Aufruf aus backend/:
  python3 scripts/update_test_durations.py <junit.xml> [<junit.serial.xml> ...]

Mehrere Dateien (paralleler und serieller Durchgang, mehrere Shards) werden zusammengezählt. Dateien,
die in keiner Eingabe vorkommen, behalten ihren bisherigen Wert; Dateien, die es nicht mehr gibt,
fallen weg. Nur Standardbibliothek - läuft auch ohne Backend-Abhängigkeiten.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
TARGET = BACKEND / "tests" / ".test_durations.json"


def _file_of(case: ET.Element) -> str | None:
    file_attr = case.get("file")
    if file_attr:
        return file_attr if file_attr.startswith("tests/") else f"tests/{Path(file_attr).name}"
    classname = case.get("classname") or ""
    # pytest: classname = "tests.test_x" bzw. "tests.test_x.TestKlasse"
    parts = classname.split(".")
    for index in range(len(parts), 0, -1):
        candidate = BACKEND / Path(*parts[:index]).with_suffix(".py")
        if candidate.is_file():
            return candidate.relative_to(BACKEND).as_posix()
    return None


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__, file=sys.stderr)
        return 2
    measured: dict[str, float] = defaultdict(float)
    for path in paths:
        for case in ET.parse(path).getroot().iter("testcase"):  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse -- liest nur JUnit-Dateien aus dem eigenen Testlauf
            name = _file_of(case)
            if name:
                measured[name] += float(case.get("time") or 0.0)
    if not measured:
        print("Keine Testfälle mit Dateizuordnung gefunden.", file=sys.stderr)
        return 1
    previous = json.loads(TARGET.read_text()) if TARGET.exists() else {}
    merged = {**previous, **{name: round(value, 2) for name, value in measured.items()}}
    existing = {name: value for name, value in merged.items() if (BACKEND / name).is_file()}
    TARGET.write_text(json.dumps(dict(sorted(existing.items())), indent=1) + "\n")
    print(f"{len(measured)} Dateien gemessen, {len(existing)} in {TARGET.relative_to(BACKEND)} "
          f"(Summe {sum(existing.values()) / 60:.1f} min)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
