"""Deploy-naher Migrationstest für 1080_protocol_classification.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1080_protocol_classification"


def _seed(engine) -> dict:
    """Abgeschlossenes Protokoll mit Ein-/Austritten (Personaldaten), eines ohne heiklen Inhalt und
    einen Entwurf - die Migration fügt Spalten an protocol und hält die Inhaltsstufe fest."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1080') RETURNING id")).scalar_one()
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id"), {"t": tenant}).scalar_one()
        protocols = {}
        for key, number, status in (("personal", "M-1", "abgeschlossen"), ("plain", "M-2", "abgeschlossen"), ("draft", "M-3", "geplant")):
            protocols[key] = conn.execute(text(
                "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
                "VALUES (:t, :tpl, 1, :n, DATE '2026-03-01', :s) RETURNING id"
            ), {"t": tenant, "tpl": template, "n": number, "s": status}).scalar_one()
        element = conn.execute(text(
            "INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'Mitglieder') RETURNING id"
        ), {"p": protocols["personal"]}).scalar_one()
        type_id = conn.execute(text("SELECT id FROM element_type WHERE code = 'entry_exit'")).scalar_one()
        render_id = conn.execute(text("SELECT min(id) FROM render_type")).scalar_one()
        conn.execute(text(
            "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
            "is_editable_snapshot, sort_index) VALUES (:e, :et, :rt, 'Ein- und Austritte', false, 0)"
        ), {"e": element, "et": type_id, "rt": render_id})
    return {"tenant": tenant, "template": template, "protocols": protocols}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand: Inhaltsstufe festgehalten, keine Mindeststufe (bleibt intern), keine automatische
    Mindeststufe; neue Protokolle wenden sie beim Abschluss an (Default true)."""
    with engine.begin() as conn:
        rows = {
            row.id: row for row in conn.execute(text(
                "SELECT id, classification, classification_min, classification_content, classification_auto FROM protocol WHERE id = ANY(:ids)"
            ), {"ids": list(ids["protocols"].values())})
        }
        personal = rows[ids["protocols"]["personal"]]
        assert (personal.classification, personal.classification_min, personal.classification_content) == (1, 0, 2)
        assert rows[ids["protocols"]["plain"]].classification_content == 0
        assert all(row.classification_auto is False for row in rows.values())
        reasons = conn.execute(text("SELECT public.hocx_protocol_content_reasons(:id)"), {"id": ids["protocols"]["personal"]}).scalar_one()
        assert reasons == ["personnel"]
        new = conn.execute(text(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
            "VALUES (:t, :tpl, 1, 'M-9', DATE '2026-04-01') RETURNING classification_auto"
        ), {"t": ids["tenant"], "tpl": ids["template"]}).scalar_one()
        assert new is True
        conn.execute(text("DELETE FROM protocol WHERE protocol_number = 'M-9' AND tenant_id = :t"), {"t": ids["tenant"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1080") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
