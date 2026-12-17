"""Deploy-naher Migrationstest fuer 1780_assistant_finance.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level), dann ``alembic upgrade head`` in einer Transaktion; danach Rueckbau
und erneut Upgrade.

1780 ist reines DDL (zwei Lese-Sichten + GRANT, keine Datenspalten): die Finanz-Basistabellen entstehen
erst zwischen BASE und head (1700-1770), darum laesst sich auf dem BASE-Stand nichts Finanzielles
saeen. Geprueft wird deshalb, dass die Sichten nach dem Upgrade existieren, selektierbar sind (leer,
mandantengebunden ueber ``hocx_rls_tenant()``) und nur ``hocx_assistant`` SELECT darauf hat - und dass
der Rueckbau sie sauber entfernt.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1780_assistant_finance"
VIEWS = ("v_assistant_finance_year", "v_assistant_finance_open")


def _seed(engine) -> dict:
    """Kein Finanz-Saatgut moeglich auf dem BASE-Stand (Finanztabellen existieren dort noch nicht)."""
    return {}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        for view in VIEWS:
            kind = conn.execute(
                text("SELECT relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                     "WHERE n.nspname = 'public' AND c.relname = :v"),
                {"v": view},
            ).scalar()
            assert kind == "v", f"{view} fehlt oder ist keine Sicht ({kind})"
            # Leer und selektierbar (ohne gebundenen Mandanten liefert hocx_rls_tenant() nichts)
            assert conn.execute(text(f"SELECT count(*) FROM public.{view}")).scalar() == 0  # noqa: S608 - fester Name
            grantees = set(conn.execute(
                text("SELECT a.grantee::regrole::text AS grantee FROM pg_class c JOIN pg_namespace n "
                     "ON n.oid = c.relnamespace, aclexplode(c.relacl) a WHERE n.nspname = 'public' "
                     "AND c.relname = :v AND a.privilege_type = 'SELECT'"),
                {"v": view},
            ).scalars())
            # Werkzeug-Rolle liest, Connector nicht (Finanzen sind fuer den Connector tabu)
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = 'hocx_assistant'")).scalar():
                assert "hocx_assistant" in grantees, view
            assert "hocx_connector" not in grantees, view


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1780") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            for view in VIEWS:
                assert conn.execute(
                    text("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                         "WHERE n.nspname = 'public' AND c.relname = :v"),
                    {"v": view},
                ).scalar() == 0, f"{view} nach downgrade noch da"
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
