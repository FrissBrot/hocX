"""Deploy-naher Migrationstest für 1540_list_classification.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1540_list_classification"


def _seed(engine) -> dict:
    """Bestand: eine Liste mit Spalte (heikler Titel) und Eintrag - bleibt nach dem Update «intern»."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1540') RETURNING id")).scalar_one()
        definition = conn.execute(
            text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Notfallkontakte 1540') RETURNING id"), {"t": tenant}
        ).scalar_one()
        conn.execute(text(
            "INSERT INTO list_column (list_definition_id, key, title, value_type, sort_index) VALUES (:d, 'k1', 'Telefon', 'text', 10)"
        ), {"d": definition})
        conn.execute(text(
            "INSERT INTO list_entry (list_definition_id, values_json) VALUES (:d, '{\"k1\": {\"text_value\": \"079\"}}'::jsonb)"
        ), {"d": definition})
    return {"tenant": tenant, "definition": definition}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT classification, classification_min FROM list_definition WHERE id = :d"), {"d": ids["definition"]}
        ).one()
        # Entscheid 12: Bestand bleibt «intern», keine Datenänderung
        assert tuple(row) == (1, 0)
        assert conn.execute(text("SELECT count(*) FROM list_entry WHERE list_definition_id = :d"), {"d": ids["definition"]}).scalar() == 1
        # Listen kennen nur «intern» und «vertraulich»
        for value in (0, 3):
            failed = False
            try:
                with conn.begin_nested():
                    conn.execute(text("UPDATE list_definition SET classification = :v WHERE id = :d"), {"v": value, "d": ids["definition"]})
            except Exception:  # noqa: BLE001 - erwartet: ck_list_definition_classification
                failed = True
            assert failed, value
        # RESTRICTIVE-Policies je Laufzeitrolle auf den vier Listentabellen (nur, wo die Rolle existiert)
        for role in ("hocx_abgabebox", "hocx_connector", "hocx_assistant"):
            if not conn.execute(text("SELECT count(*) FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
                continue
            tables = set(conn.execute(text(
                "SELECT tablename FROM pg_policies WHERE schemaname = 'public' AND permissive = 'RESTRICTIVE' AND cmd = 'SELECT' "
                "AND :r = ANY(roles) AND policyname LIKE '%_classification_%' AND tablename LIKE 'list_%'"
            ), {"r": role}).scalars())
            assert tables == {"list_definition", "list_entry", "list_column", "list_assignment"}, (role, tables)


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1540") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
