#!/usr/bin/env python3
"""Changelog aus Fragmenten zusammensetzen (changelog.d/, Format: changelog.d/README.md).

    changelog-assemble.py --preview                    [Unveröffentlicht]-Abschnitt ausgeben (schreibt nichts)
    changelog-assemble.py --check                      Fragmente prüfen (Rubrik gültig, nicht leer)
    changelog-assemble.py --release X.Y.Z [--date D]   Abschnitt «## [X.Y.Z] - Datum» oben in CHANGELOG.md
                                                       einsetzen und die Fragmente löschen
Ohne ausdrückliches --release wird nichts verändert. `--root` wählt ein anderes Repo-Verzeichnis.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changelog_fragments as cf  # noqa: E402

_ANCHOR = re.compile(r"(?m)^## \[Unveröffentlicht\][^\n]*\n")
_NEXT = re.compile(r"(?m)^## ")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--release", metavar="X.Y.Z")
    parser.add_argument("--date", metavar="JJJJ-MM-TT")
    args = parser.parse_args()
    if not (args.preview or args.check or args.release):
        parser.error("--preview, --check oder --release angeben")
    root: Path = args.root
    fragments = cf.load_fragments(root)
    errors = cf.validate(fragments)

    if args.check:
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print(f"Changelog-Fragmente: ok ({len(fragments)} Fragmente)")
        return 0

    if args.preview:
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print("## [Unveröffentlicht]\n")
        print(cf.assemble(fragments) or "(keine Fragmente)")
        return 0

    version = args.release
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        print(f"Ungültige Version: {version}", file=sys.stderr)
        return 1
    date = args.date or datetime.date.today().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        print(f"Ungültiges Datum: {date}", file=sys.stderr)
        return 1
    if errors or not fragments:
        print("\n".join(errors) or "Keine Fragmente in changelog.d/ - nichts zu veröffentlichen.", file=sys.stderr)
        return 1
    changelog_path = root / "CHANGELOG.md"
    changelog = changelog_path.read_text(encoding="utf-8")
    if re.search(rf"(?m)^## \[{re.escape(version)}\]", changelog):
        print(f"CHANGELOG.md enthält {version} bereits.", file=sys.stderr)
        return 1
    anchor = _ANCHOR.search(changelog)
    if not anchor:
        print("Abschnitt «## [Unveröffentlicht]» fehlt in CHANGELOG.md.", file=sys.stderr)
        return 1
    following = _NEXT.search(changelog, anchor.end())
    unreleased_body = changelog[anchor.end(): following.start() if following else len(changelog)]
    if re.search(r"(?m)^(### |- )", unreleased_body):
        print("[Unveröffentlicht] in CHANGELOG.md enthält Einträge - erst in Fragmente überführen.", file=sys.stderr)
        return 1
    section = f"## [{version}] - {date}\n\n{cf.assemble(fragments)}\n\n"
    insert_at = following.start() if following else len(changelog)
    changelog_path.write_text(changelog[:anchor.end()] + unreleased_body.rstrip("\n") + "\n\n" + section + changelog[insert_at:].lstrip("\n"), encoding="utf-8")
    for path in cf.fragment_paths(root):
        path.unlink()
    print(f"CHANGELOG.md: ## [{version}] - {date} mit {len(fragments)} Fragmenten, Fragmente gelöscht.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
