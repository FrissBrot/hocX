"""Deploy-naher Migrationstest für 1320_protocol_block_origin.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1320_protocol_block_origin"


def _seed(engine) -> dict:
    """Bestand vor 1.16: im Editor hinzugefügte Traktanden (Textblock mit dem Titel des Traktandums)
    in einem offenen und einem abgeschlossenen Protokoll, dazu ein gewöhnlicher Vorlagen-Block."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1320') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        text_type = q("SELECT id FROM element_type WHERE code = 'text'")
        render_id = q("SELECT min(id) FROM render_type")

        def protocol(number: str, status: str):
            return q(
                "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
                "VALUES (:t, :tpl, 1, :n, :n, DATE '2026-02-01', :s) RETURNING id",
                t=tenant, tpl=template, n=number, s=status,
            )

        def element(protocol_id: int, title: str, origin: str, sort: int):
            return q(
                "INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot, element_title_snapshot, origin) "
                "VALUES (:p, :s, :n, :n, :o) RETURNING id",
                p=protocol_id, s=sort, n=title, o=origin,
            )

        def block(element_id: int, title: str, config: dict):
            return q(
                "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
                "is_editable_snapshot, sort_index, configuration_snapshot_json) VALUES (:e, :et, :rt, :title, true, 10, CAST(:c AS jsonb)) RETURNING id",
                e=element_id, et=text_type, rt=render_id, title=title, c=json.dumps(config),
            )

        open_protocol = protocol("M-1", "geplant")
        closed = protocol("M-2", "abgeschlossen")
        custom = {"agenda_custom_block": True, "title_as_subtitle": False, "default_content": ""}
        open_custom = block(element(open_protocol, "Kostüme", "protocol", 10), "Kostüme", custom)
        open_renamed = block(element(open_protocol, "Neu", "protocol", 20), "Alter Name", custom)
        closed_custom = block(element(closed, "Kostüme", "protocol", 10), "Kostüme", custom)
        template_block = block(element(open_protocol, "Begrüssung", "template", 30), "Begrüssung", {"source_sort_index": 10})
    return {"open_custom": open_custom, "open_renamed": open_renamed, "closed_custom": closed_custom, "template_block": template_block}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        rows = {
            row.id: row for row in conn.execute(text(
                "SELECT id, origin, config_customized, template_config_snapshot, title_snapshot FROM protocol_element_block "
                "WHERE id IN (:a, :b, :c, :d)"
            ), {"a": ids["open_custom"], "b": ids["open_renamed"], "c": ids["closed_custom"], "d": ids["template_block"]})
        }
        assert rows[ids["open_custom"]].origin == "protocol"
        assert rows[ids["closed_custom"]].origin == "protocol"
        assert rows[ids["template_block"]].origin == "template"
        assert not any(row.config_customized or row.template_config_snapshot for row in rows.values())
        # Doppelter Titel nur in offenen Protokollen geleert; abweichende Titel und Vorlagen-Blöcke bleiben
        assert rows[ids["open_custom"]].title_snapshot == ""
        assert rows[ids["closed_custom"]].title_snapshot == "Kostüme"
        assert rows[ids["open_renamed"]].title_snapshot == "Alter Name"
        assert rows[ids["template_block"]].title_snapshot == "Begrüssung"


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1320") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
