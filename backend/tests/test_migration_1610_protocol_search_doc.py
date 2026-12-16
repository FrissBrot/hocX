"""Deploy-naher Migrationstest für 1610_protocol_search_doc.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1610_protocol_search_doc"


def _seed(engine) -> dict:
    """Bestand vor 1.17: abgeschlossenes Protokoll mit Text, Aufzählung und ausgeblendetem Block, dazu
    ein Termin mit Rückmeldungen (Tabellen, die die Migration berührt bzw. freigibt)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1610') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        render_id = q("SELECT min(id) FROM render_type")
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'M-1610', 'Sitzung', DATE '2026-03-01', 'abgeschlossen') RETURNING id", t=tenant, tpl=template,
        )
        element = q("INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 10, 'Budget') RETURNING id",
                    p=protocol)

        def block(code: str, sort: int, config: str = "{}", export_visible: bool = True):
            return q(
                "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
                "is_editable_snapshot, sort_index, configuration_snapshot_json, export_visible_snapshot) "
                "VALUES (:e, (SELECT id FROM element_type WHERE code = :c), :rt, 'Block', true, :s, CAST(:cfg AS jsonb), :v) RETURNING id",
                e=element, c=code, rt=render_id, s=sort, cfg=config, v=export_visible,
            )

        text_block = block("text", 10)
        q("INSERT INTO protocol_text (protocol_element_block_id, content) VALUES (:b, 'Budget 2027 **beschlossen**') RETURNING id", b=text_block)
        bullets = block("bullet_list", 20, '{"bullet_items": ["Zelt", "Kocher"]}')
        hidden = block("text", 30, export_visible=False)
        q("INSERT INTO protocol_text (protocol_element_block_id, content) VALUES (:b, 'Unsichtbar') RETURNING id", b=hidden)
    return {"protocol": protocol, "text_block": text_block, "bullets": bullets, "hidden": hidden}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        rows = {row.protocol_element_block_id: row for row in conn.execute(text(
            "SELECT protocol_element_block_id, body, element_title, haystack FROM protocol_search_doc WHERE protocol_id = :p"
        ), {"p": ids["protocol"]})}
        assert set(rows) == {ids["text_block"], ids["bullets"]}
        assert rows[ids["text_block"]].body == "Budget 2027 **beschlossen**" and rows[ids["text_block"]].element_title == "Budget"
        assert "zelt" in rows[ids["bullets"]].haystack
        # Trigger aktiv: Speichern pflegt den Index (danach zurück)
        conn.execute(text("UPDATE protocol_text SET content = 'Neu' WHERE protocol_element_block_id = :b"), {"b": ids["text_block"]})
        assert conn.execute(text("SELECT body FROM protocol_search_doc WHERE protocol_element_block_id = :b"),
                            {"b": ids["text_block"]}).scalar() == "Neu"
        conn.execute(text("UPDATE protocol_text SET content = 'Budget 2027 **beschlossen**' WHERE protocol_element_block_id = :b"),
                     {"b": ids["text_block"]})
        if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = 'hocx_connector'")).scalar():
            assert conn.execute(text("SELECT has_table_privilege('hocx_connector', 'protocol_search_doc', 'SELECT')")).scalar()
            # Rückmeldungen nur die Spalten für Zahlen
            assert conn.execute(text("SELECT has_column_privilege('hocx_connector', 'event_attendance', 'rsvp', 'SELECT')")).scalar()
            assert not conn.execute(text(
                "SELECT has_column_privilege('hocx_connector', 'event_attendance', 'participant_name_snapshot', 'SELECT')")).scalar()
            assert not conn.execute(text("SELECT has_table_privilege('hocx_connector', 'event_attendance_reason', 'SELECT')")).scalar()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1610") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
