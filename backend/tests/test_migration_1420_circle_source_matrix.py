"""Deploy-naher Migrationstest für 1420_circle_source_matrix (Lesekreise aus Matrizen, 1.17 L4).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags, Daten in den
berührten Tabellen (circle, circle_source mit Listen-Quelle), dann ``alembic upgrade head`` in einer
Transaktion; danach eine Matrix-Quelle anlegen, Rückbau auf die vorherige Revision (Matrix-Quelle und
ihre abgeleiteten Zeilen weg, Kreis bleibt mit den von Hand gesetzten Personen) und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1420_circle_source_matrix"


def _previous() -> str:
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{REVISION}.py").read_text()
    return source.split('down_revision = "', 1)[1].split('"', 1)[0]


def _seed(engine) -> dict:
    """Mandant mit Vorlage, Kreis und von Hand gesetzter Person (circle_source entsteht erst in 1160)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1420') RETURNING id")).scalar_one()
        person = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1420', FALSE) RETURNING id"), {"t": tenant}
        ).scalar_one()
        circle = conn.execute(text("INSERT INTO circle (tenant_id, name) VALUES (:t, 'Leitung') RETURNING id"), {"t": tenant}).scalar_one()
        conn.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, user_id) VALUES (:t, :c, 'user', :u)"),
                     {"t": tenant, "c": circle, "u": person})
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorlage 1420') RETURNING id"), {"t": tenant}).scalar_one()
    return {"tenant": tenant, "person": person, "circle": circle, "template": template}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM circle_member WHERE circle_id = :c"), {"c": ids["circle"]}).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM circle WHERE source_key IS NOT NULL")).scalar() == 0
        columns = set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'circle_source'"
        )).scalars())
        assert {"template_element_id", "matrix_block_key", "matrix_row_id", "matrix_column_id", "source_protocol_id", "pending_protocol_id"} <= columns


def _matrix_source(engine, ids: dict) -> int:
    """Matrix-Quelle mit abgeleitetem Mitglied; unvollständige Matrix-Quelle scheitert am CHECK."""
    with engine.begin() as conn:
        t = ids["tenant"]
        definition = conn.execute(text(
            "INSERT INTO element_definition (tenant_id, element_type_id, render_type_id, title, configuration_json) "
            "VALUES (:t, (SELECT id FROM element_type WHERE code = 'matrix'), (SELECT min(id) FROM render_type), 'Einteilung', '{}'::jsonb) RETURNING id"
        ), {"t": t}).scalar_one()
        element = conn.execute(text(
            "INSERT INTO template_element (template_id, element_definition_id, sort_index, section_name) VALUES (:tpl, :d, 10, 'Einteilung') RETURNING id"
        ), {"tpl": ids["template"], "d": definition}).scalar_one()
        source = conn.execute(text(
            "INSERT INTO circle_source (tenant_id, kind, template_element_id, matrix_block_key, matrix_row_id) "
            "VALUES (:t, 'matrix_row', :e, '7', 'r1') RETURNING id"
        ), {"t": t, "e": element}).scalar_one()
        other = conn.execute(text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Aus Matrix', FALSE) RETURNING id"),
                             {"t": t}).scalar_one()
        conn.execute(text("UPDATE circle SET source_id = :s WHERE id = :c"), {"s": source, "c": ids["circle"]})
        conn.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, user_id, source_id) VALUES (:t, :c, 'user', :u, :s)"),
                     {"t": t, "c": ids["circle"], "u": other, "s": source})
        failed = False
        try:
            with conn.begin_nested():
                conn.execute(text("INSERT INTO circle_source (tenant_id, kind, template_element_id) VALUES (:t, 'matrix_row', :e)"),
                             {"t": t, "e": element})
        except Exception:  # noqa: BLE001 - erwartet: ck_circle_source_columns
            failed = True
        assert failed
    return source


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1420") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        source = _matrix_source(engine, ids)
        previous = _previous()
        ok(alembic(url, "downgrade", previous))
        assert version(engine) == previous
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM circle_source WHERE id = :s"), {"s": source}).scalar() == 0
            assert conn.execute(text("SELECT source_id FROM circle WHERE id = :c"), {"c": ids["circle"]}).scalar() is None
            assert conn.execute(text("SELECT count(*) FROM circle_member WHERE circle_id = :c"), {"c": ids["circle"]}).scalar() == 1

        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
