#!/usr/bin/env python3
"""Warnt, wenn ein PR eine neue Funktion (Fragment «Neu») ohne Benutzerdoku bringt.

Prüft im Diff gegen die Basis: kommt ein neues changelog.d-Fragment mit Rubrik «Neu» und ändert der
PR nichts unter docs-site/docs/benutzer/, gibt das Skript eine GitHub-Warnung (`::warning::`) aus.
Ausnahme: das Fragment enthält die Zeile «Doku: nicht nötig – <Grund>». Nicht blockierend: Exit 0.

    python3 scripts/check-docs-updated.py --base origin/release/1.14-int
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changelog_fragments as cf  # noqa: E402

DOCS_PREFIX = "docs-site/docs/benutzer/"
# «Doku: nicht nötig – Grund» (Gedankenstrich, Bindestrich oder Doppelpunkt); Grund ist Pflicht
EXEMPT = re.compile(r"^\W*Doku:\s*nicht nötig\s*[–—:-]\s*\S+", re.I | re.M)


def has_exemption(body: str) -> bool:
    return bool(EXEMPT.search(body))


def evaluate(new_fragments: dict[str, str], changed_files: list[str]) -> list[str]:
    """Meldungen zu neuen «Neu»-Fragmenten ohne Doku-Änderung. new_fragments: Pfad -> Dateitext."""
    if any(path.startswith(DOCS_PREFIX) for path in changed_files):
        return []
    messages = []
    for path, text in sorted(new_fragments.items()):
        fragment = cf.parse_text(Path(path).stem, text)
        if fragment.rubrik != "Neu" or has_exemption(fragment.body):
            continue
        messages.append(
            f"{path}: Neue Funktion ohne Änderung unter {DOCS_PREFIX}. Benutzerdoku im selben Change "
            "nachführen oder im Fragment eine Zeile «Doku: nicht nötig – <Grund>» ergänzen."
        )
    return messages


def git(*args: str, root: Path) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def collect(base: str, root: Path) -> tuple[dict[str, str], list[str]]:
    changed, added = [], []
    for line in git("diff", "--name-status", f"{base}...HEAD", root=root).splitlines():
        status, _, path = line.partition("\t")
        path = path.split("\t")[-1]
        changed.append(path)
        if status.startswith("A") and path.startswith(cf.FRAGMENT_DIR + "/") and path.endswith(".md") \
                and Path(path).name.lower() != "readme.md":
            added.append(path)
    return {p: (root / p).read_text(encoding="utf-8") for p in added}, changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="Basis-Ref des PR, z. B. origin/main")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    args = parser.parse_args()
    try:
        fragments, changed = collect(args.base, Path(args.root))
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"::warning::Doku-Prüfung übersprungen: {exc}")
        return 0
    messages = evaluate(fragments, changed)
    for message in messages:
        print(f"::warning::{message}")
    if not messages:
        print("Doku-Prüfung: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
