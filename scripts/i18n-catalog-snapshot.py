#!/usr/bin/env python3
"""Zusammengeführte Kataloge je App und Sprache als JSON mit sortierten Keys ausgeben.

    python3 scripts/i18n-catalog-snapshot.py <zielordner>

Nachweis, dass eine Aufteilung in Teildateien den Katalog nicht verändert: vor und nach dem
Umbau je einen Ordner erzeugen und mit ``diff -r`` vergleichen (gleiche Bytes = gleicher Katalog).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n_catalog import load_catalog  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    for app in ("frontend", "abgabebox-frontend"):
        for locale_dir in sorted(p for p in (ROOT / app / "messages").iterdir() if p.is_dir()):
            target = out / app / f"{locale_dir.name}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            catalog = load_catalog(locale_dir)
            target.write_text(json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Kataloge geschrieben nach {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
