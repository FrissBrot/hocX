"""Helfer für Migrationstests, die den Deploy abbilden (kein Test, wird von Testdateien importiert).

``scripts/deploy.sh`` fährt ``alembic upgrade head`` für ALLE ausstehenden Migrationen in EINER
Transaktion (alembic/env.py). Einzeltests, die eine Migrationsfunktion direkt aufrufen, sehen
Fehler dieser Art nicht (Beispiel 1.13.1: 0790 brach beim Update ab, weil zurückgestellte
Trigger-Ereignisse das spätere ALTER TABLE blockierten; siehe test_migration_1_13_chain.py).

Standardablauf (``deploy_upgrade``):
  1. Kopie der migrierten Test-Datenbank (pg_dump),
  2. Rückbau auf den Stand des letzten Release-Tags (``base_revision``),
  3. ``seed(engine)`` füllt ALLE von der Migration berührten Tabellen mit realistischen Daten,
  4. ``alembic upgrade head`` als eigener Prozess (eine Transaktion, wie im Deploy),
  5. Ergebnis prüfen (die Testdatei), optional ``alembic downgrade`` und erneut ``upgrade``.

Eine Testdatei entsteht mit ``python3 scripts/new-migration.py <slug>`` (Gerüst
backend/tests/test_migration_<nummer>_<slug>.py); ältere Tests bleiben unverändert.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.pool import NullPool

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _libpq(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


@contextmanager
def deploy_db(prefix: str = "mig") -> Iterator[tuple[URL, Engine]]:
    """Eigene Datenbank als Kopie der migrierten Test-Datenbank (die Vorlage bleibt unberührt)."""
    source = make_url(os.environ["DATABASE_URL"])
    name = f"hocx_{prefix}_{uuid.uuid4().hex[:8]}"
    target = source.set(database=name)
    admin = create_engine(source.set(database="postgres"), poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))  # sql-ok: Name aus fester Vorsilbe + uuid-Hex
    try:
        dump = subprocess.Popen(["pg_dump", "--no-sync", _libpq(source)], stdout=subprocess.PIPE)
        restore = subprocess.run(["psql", "-q", "-v", "ON_ERROR_STOP=1", _libpq(target)], stdin=dump.stdout, capture_output=True)
        dump.stdout.close()
        assert dump.wait() == 0 and restore.returncode == 0, restore.stderr[-2000:]
        engine = create_engine(target, poolclass=NullPool)
        try:
            yield target, engine
        finally:
            engine.dispose()
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))  # sql-ok: wie oben
        admin.dispose()


def alembic(url: URL, *args: str) -> subprocess.CompletedProcess:
    """alembic als eigener Prozess aus backend/ (wie im Deploy-Container), Paket ``app`` importierbar."""
    python_path = os.pathsep.join(filter(None, [str(BACKEND_ROOT), os.environ.get("PYTHONPATH")]))
    env = {**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False), "PYTHONPATH": python_path}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND_ROOT, env=env, capture_output=True, text=True, timeout=600)


def ok(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]


def version(engine: Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def deploy_upgrade(url: URL, engine: Engine, base_revision: str, seed: Callable[[Engine], Any]) -> Any:
    """Rückbau auf ``base_revision`` (Stand des letzten Release), ``seed`` ausführen, dann ``upgrade head``.

    Gibt zurück, was ``seed`` liefert (z. B. IDs der angelegten Zeilen) - die Testdatei prüft damit
    das Ergebnis. Der Aufruf scheitert, wenn Rückbau oder Upgrade (eine Transaktion) fehlschlagen.
    """
    head = version(engine)
    ok(alembic(url, "downgrade", base_revision))
    assert version(engine) == base_revision
    seeded = seed(engine)
    ok(alembic(url, "upgrade", "head"))
    assert version(engine) == head
    return seeded


class SeedColumns:
    """Fingerabdruck über die Spalten, die es beim Seed gab (Stand vor der geprüften Migration).

    Ein Hash über ganze Zeilen (``to_jsonb(x)``) ändert sich, sobald eine SPÄTERE Migration der Kette eine Spalte
    ergänzt (neuer Schlüssel mit ``null``) - der Test eines früheren Pakets fällt dann, obwohl keine Altdaten geändert
    wurden. Darum hält der erste Aufruf je Tabelle (im Seed, vor ``upgrade head``) die Spaltenliste fest; alle
    späteren Fingerabdrücke vergleichen genau diese Spalten. Die Aussage bleibt: jede beim Seed vorhandene Spalte jeder
    Zeile ist nach Upgrade, Rückbau und erneutem Upgrade unverändert (eine weggefallene Spalte ergäbe ``null`` und
    damit einen anderen Hash)."""

    def __init__(self) -> None:
        self._columns: dict[str, list[str]] = {}

    def columns(self, conn, table: str) -> list[str]:
        if table not in self._columns:
            self._columns[table] = list(conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = :t "
                "ORDER BY ordinal_position"), {"t": table}).scalars())
            assert self._columns[table], table
        return self._columns[table]

    def row_hash(self, conn, table: str, sql: str, params: dict, drop: tuple[str, ...] = ()) -> str | None:
        """md5 über alle Zeilen von ``sql`` (muss ``id`` liefern), je Zeile nur die beim Seed vorhandenen Spalten."""
        cols = [c for c in self.columns(conn, table) if c not in drop]
        return conn.execute(text(
            "SELECT md5(string_agg((SELECT jsonb_object_agg(k, to_jsonb(x) -> k) FROM unnest(CAST(:cols AS text[])) AS k)::text, "
            f"'|' ORDER BY x.id)) FROM ({sql}) x"  # sql-ok: feste Abfragen aus den Testdateien
        ), {**params, "cols": cols}).scalar_one()
