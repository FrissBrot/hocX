"""Aufteilung der Suite auf CI-Shards nach Laufzeit (HOCX_TEST_SHARD="<k>/<n>", k ab 1).

Einheit ist die Testdatei: Modul-Fixtures bleiben zusammen, und die Zuteilung ist für jeden
xdist-Worker und jeden Durchgang (parallel / serial) gleich, weil sie nur von der gesammelten
Dateiliste und tests/.test_durations.json abhängt. Verteilt wird gierig (längste Datei zuerst an
den Shard mit der kleinsten Summe); Dateien ohne gemessene Dauer werden über die Testanzahl
geschätzt. Jede Datei landet in genau einem Shard - es geht kein Test verloren.

HOCX_TEST_SHARD_REPORT=<pfad>: schreibt {"shard", "shards", "total", "selected", "files"} -
der Sammeljob in der CI prüft damit, dass die Summe aller Shards die ganze Suite ergibt.

Dauern neu messen (nach grösseren Verschiebungen, nicht nötig für jede neue Datei):
  scripts/pytest-parallel.sh --junitxml=/tmp/junit.xml && python3 scripts/update_test_durations.py /tmp/junit.xml
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path

DURATIONS_FILE = Path(__file__).with_name(".test_durations.json")


def _parse(spec: str) -> tuple[int, int]:
    try:
        index, count = (int(part) for part in spec.split("/", 1))
    except ValueError as exc:
        raise SystemExit(f"HOCX_TEST_SHARD={spec!r}: erwartet <k>/<n>, z. B. 2/6") from exc
    if not (count >= 1 and 1 <= index <= count):
        raise SystemExit(f"HOCX_TEST_SHARD={spec!r}: k muss zwischen 1 und n liegen")
    return index, count


def _file_of(item) -> str:
    return item.nodeid.split("::", 1)[0]


def _parallel_workers() -> int:
    value = os.environ.get("HOCX_TEST_WORKERS", "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else 1


def assign(files: dict[str, int], durations: dict[str, float], count: int, serial: set[str] = frozenset(), workers: int = 1) -> dict[str, int]:
    """Datei -> Shard-Index (0-basiert). files: Datei -> Anzahl Tests.

    Dateien mit Marker `serial` laufen im Shard allein nach dem parallelen Durchgang - sie zählen
    deshalb `workers`-fach (so viel Wandzeit, wie parallele Dateien dieser Summe brauchen)."""
    known = [durations[f] / n for f, n in files.items() if f in durations and n]
    per_test = sorted(known)[len(known) // 2] if known else 1.0
    weight = {f: durations.get(f, per_test * n) * (workers if f in serial else 1) for f, n in files.items()}
    loads = [0.0] * count
    result: dict[str, int] = {}
    for name in sorted(files, key=lambda f: (-weight[f], f)):
        target = min(range(count), key=lambda i: (loads[i], i))
        result[name] = target
        loads[target] += weight[name]
    return result


def select_shard(config, items) -> None:
    spec = os.environ.get("HOCX_TEST_SHARD", "").strip()
    if not spec:
        return
    index, count = _parse(spec)
    files: dict[str, int] = defaultdict(int)
    serial: set[str] = set()
    for item in items:
        files[_file_of(item)] += 1
        if item.get_closest_marker("serial") is not None:
            serial.add(_file_of(item))
    durations = json.loads(DURATIONS_FILE.read_text()) if DURATIONS_FILE.exists() else {}
    mapping = assign(dict(files), durations, count, serial, _parallel_workers())
    selected = [item for item in items if mapping[_file_of(item)] == index - 1]
    deselected = [item for item in items if mapping[_file_of(item)] != index - 1]
    report = os.environ.get("HOCX_TEST_SHARD_REPORT")
    if report and os.environ.get("PYTEST_XDIST_WORKER", "gw0") == "gw0":
        Path(report).write_text(
            json.dumps(
                {
                    "shard": index,
                    "shards": count,
                    "total": len(items),
                    "selected": len(selected),
                    "files": sorted(f for f, s in mapping.items() if s == index - 1),
                },
                indent=1,
            )
        )
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected
