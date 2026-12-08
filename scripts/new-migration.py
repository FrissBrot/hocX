#!/usr/bin/env python3
"""Neue Alembic-Migration samt Deploy-Testgerüst anlegen (nie Nummern von Hand vergeben).

    python3 scripts/new-migration.py <slug> [--title "Kurzbeschreibung"] [--no-test]

Liest den aktuellen Head aus backend/alembic/versions, vergibt die nächste Nummer in 10er-Schritten
(0850 -> 0860) und legt an:
  - backend/alembic/versions/<nummer>_<slug>.py   (revision = Dateiname, down_revision = bisheriger Head)
  - backend/tests/test_migration_<nummer>_<slug>.py   (Deploy-Test: Stand des letzten Release-Tags ->
    head in EINER Transaktion mit Daten in allen berührten Tabellen; Helfer backend/tests/migration_deploy.py)
Der Slug ist klein_geschrieben mit Unterstrichen; die revision darf höchstens 32 Zeichen lang sein.
Parallele Branches vergeben dieselbe Nummer: die CI (scripts/check-migration-chain.py) meldet dann
einen zweiten Head - die spätere Migration mit neuem Aufruf dieses Skripts umbenennen/umhängen.
"""
import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import migration_chain as mc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

MIGRATION = '''"""{title}

Revision ID: {revision}
Revises: {down}
Create Date: {date}
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "{revision}"
down_revision = "{down}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Neue Tabelle mit Mandantendaten: tenant_id NOT NULL + RLS-Policy im selben Change (SECURITY-RULES).
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: Daten ändern UND danach
    # ALTER TABLE auf derselben Tabelle kann an zurückgestellten Triggern scheitern - der Deploy-Test
    # (backend/tests/test_migration_{number}_{slug}.py) prüft genau das.
    pass


def downgrade() -> None:
    pass
'''

TEST = '''"""Deploy-naher Migrationstest für {revision}.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags ({base}),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags {tag} (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "{base}"
REVISION = "{revision}"


def _seed(engine) -> dict:
    """Realistische Daten auf dem Schema-Stand BASE_REVISION in ALLEN berührten Tabellen."""
    # Gerüst ausfüllen: Mandant, abhängige Tabellen, Randfälle (leer, NULL, abgeschlossen), IDs zurückgeben.
    # Eine Migration ohne Daten braucht diesen Test nicht (scripts/new-migration.py --no-test).
    raise NotImplementedError("_seed und _assert_upgraded ausfüllen")


def _assert_upgraded(engine, ids: dict) -> None:
    """Ergebnis der Migration prüfen (Spalten, Backfill, Trigger wieder aktiv, Zähler unverändert)."""
    raise NotImplementedError("_seed und _assert_upgraded ausfüllen")


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("{short}") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
'''


def release_base(chain_root: Path) -> tuple[str | None, str | None]:
    """(Tag, Head-Revision) des neuesten Release-Tags vX.Y.Z, sofern Tags vorhanden sind."""
    tags = subprocess.run(["git", "tag", "--list", "v[0-9]*.[0-9]*.[0-9]*"], cwd=chain_root, capture_output=True, text=True).stdout.split()
    tags = [t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    if not tags:
        return None, None
    tag = max(tags, key=lambda t: tuple(int(x) for x in t[1:].split(".")))
    listing = subprocess.run(["git", "ls-tree", "--name-only", tag, f"{mc.VERSIONS}/"], cwd=chain_root, capture_output=True, text=True)
    migrations = []
    for path in listing.stdout.split():
        if path.endswith(".py") and not path.endswith("__init__.py"):
            text = subprocess.run(["git", "show", f"{tag}:{path}"], cwd=chain_root, capture_output=True, text=True).stdout
            migrations.append(mc.parse_text(Path(path).name, text))
    head = mc.heads(migrations)
    return (tag, head[0]) if len(head) == 1 else (tag, None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("slug")
    parser.add_argument("--title", help="Kurzbeschreibung (Docstring der Migration)")
    parser.add_argument("--no-test", action="store_true", help="kein Deploy-Testgerüst anlegen")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root: Path = args.root

    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.slug):
        sys.exit("Slug: nur a-z, 0-9 und Unterstrich, beginnt mit einem Buchstaben")
    chain = mc.read_chain(root)
    found = mc.problems(chain)
    if found:
        sys.exit("Migrationskette fehlerhaft, erst beheben:\n  - " + "\n  - ".join(found))
    head = mc.heads(chain)[0]
    number = mc.next_number(chain)
    revision = f"{number:04d}_{args.slug}"
    if len(revision) > mc.MAX_REVISION_LENGTH:
        sys.exit(f"revision «{revision}» hat {len(revision)} Zeichen, erlaubt sind {mc.MAX_REVISION_LENGTH} - kürzerer Slug")

    title = args.title or args.slug.replace("_", " ").capitalize()
    versions_file = root / mc.VERSIONS / f"{revision}.py"
    versions_file.write_text(MIGRATION.format(title=title, revision=revision, down=head, date=datetime.date.today().isoformat(), number=f"{number:04d}", slug=args.slug), encoding="utf-8")
    print(f"angelegt: {versions_file.relative_to(root)}  (down_revision {head})")

    if not args.no_test:
        tag, base = release_base(root)
        if base is None:
            print("Hinweis: kein Release-Tag gefunden (git fetch --tags) - BASE_REVISION im Test von Hand setzen", file=sys.stderr)
        test_file = root / "backend/tests" / f"test_migration_{number:04d}_{args.slug}.py"
        test_file.write_text(TEST.format(revision=revision, base=base or head, tag=tag or "(unbekannt)", short=f"m{number:04d}"), encoding="utf-8")
        print(f"angelegt: {test_file.relative_to(root)}  (Basis {base or head} = Stand {tag or 'Head vor dieser Migration'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
