"""Deploy-naher Migrationstest für 1440_circle_source_filter_option (Lesekreis-Filter über Option, 1.17 L3).

Stand des letzten Release-Tags (circle_source entsteht erst in 1160, daher Kreis mit Mitglied als
Ausgangsdaten), ``alembic upgrade head`` in einer Transaktion; danach eine Listen-Quelle mit
Text-Filter (Bestand) und eine mit Options-Filter anlegen. Rückbau auf die vorherige Revision: der
Text-Filter bleibt unverändert, die Quelle mit Options-Filter wird «Quelle fehlt» (Kreis behält seine
Mitglieder, nichts wird weiter). Danach erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1100_protocol_classification"
REVISION = "1440_circle_source_filter_option"


def _previous() -> str:
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{REVISION}.py").read_text()
    return source.split('down_revision = "', 1)[1].split('"', 1)[0]


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1440') RETURNING id")).scalar_one()
        person = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1440', FALSE) RETURNING id"), {"t": tenant}
        ).scalar_one()
        circle = conn.execute(text("INSERT INTO circle (tenant_id, name) VALUES (:t, 'Technik') RETURNING id"), {"t": tenant}).scalar_one()
        conn.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, user_id) VALUES (:t, :c, 'user', :u)"),
                     {"t": tenant, "c": circle, "u": person})
    return {"tenant": tenant, "person": person, "circle": circle}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        columns = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'circle_source'")).scalars())
        assert {"filter_option_id", "filter_bool"} <= columns
        assert conn.execute(text("SELECT count(*) FROM circle_member WHERE circle_id = :c"), {"c": ids["circle"]}).scalar() == 1


def _sources(engine, ids: dict) -> dict:
    """Liste mit Text- und Auswahl-Spalte, Quelle mit Text-Filter und Quelle mit Options-Filter."""
    with engine.begin() as conn:
        t = ids["tenant"]
        definition = conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Gruppen') RETURNING id"), {"t": t}).scalar_one()

        def column(key: str, value_type: str, config: str) -> int:
            return conn.execute(text(
                "INSERT INTO list_column (list_definition_id, key, title, value_type, sort_index, config_json) "
                "VALUES (:d, :k, :k, :v, 10, CAST(:c AS jsonb)) RETURNING id"
            ), {"d": definition, "k": key, "v": value_type, "c": config}).scalar_one()

        person = column("k1", "participants", "{}")
        area = column("k2", "text", "{}")
        choice = column("k3", "choice", '{"options": [{"id": "optTech", "label": "Technik"}]}')
        text_source = conn.execute(text(
            "INSERT INTO circle_source (tenant_id, kind, list_definition_id, person_column_id, filter_column_id, filter_value) "
            "VALUES (:t, 'list_column', :d, :p, :f, 'Technik') RETURNING id"
        ), {"t": t, "d": definition, "p": person, "f": area}).scalar_one()
        option_source = conn.execute(text(
            "INSERT INTO circle_source (tenant_id, kind, list_definition_id, person_column_id, filter_column_id, filter_option_id) "
            "VALUES (:t, 'list_column', :d, :p, :f, 'optTech') RETURNING id"
        ), {"t": t, "d": definition, "p": person, "f": choice}).scalar_one()
        conn.execute(text("UPDATE circle SET source_id = :s WHERE id = :c"), {"s": option_source, "c": ids["circle"]})
        failed = False
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO circle_source (tenant_id, kind, list_definition_id, person_column_id, filter_column_id) "
                    "VALUES (:t, 'list_column', :d, :p, :f)"
                ), {"t": t, "d": definition, "p": person, "f": choice})
        except Exception:  # noqa: BLE001 - erwartet: ck_circle_source_filter (Filterspalte ohne Wert)
            failed = True
        assert failed
    return {"text": text_source, "option": option_source}


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1440") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        sources = _sources(engine, ids)
        previous = _previous()
        ok(alembic(url, "downgrade", previous))
        assert version(engine) == previous
        with engine.begin() as conn:
            kept = conn.execute(text("SELECT list_definition_id, filter_value FROM circle_source WHERE id = :s"), {"s": sources["text"]}).one()
            assert kept.list_definition_id is not None and kept.filter_value == "Technik"
            missing = conn.execute(text("SELECT list_definition_id, filter_column_id FROM circle_source WHERE id = :s"),
                                   {"s": sources["option"]}).one()
            assert missing.list_definition_id is None and missing.filter_column_id is None
            assert conn.execute(text("SELECT count(*) FROM circle_member WHERE circle_id = :c"), {"c": ids["circle"]}).scalar() == 1

        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
