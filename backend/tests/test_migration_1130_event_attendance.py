"""Deploy-naher Migrationstest für 1130_event_attendance.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1130_event_attendance"


def _seed(engine) -> dict:
    """Bestand vor 1.16: Protokoll ohne Termin mit Anwesenheitsblock und Matrix-Spalte mit Termin,
    zwei Protokolle derselben Vorlage am selben Termin (eines abgeschlossen)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1110') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        anna = q("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Anna Muster', 'anna-1110@example.com') RETURNING id", t=tenant)
        beat = q("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Beat Keller', 'beat-1110@example.com') RETURNING id", t=tenant)
        anna_public = q("SELECT public_id::text FROM app_user WHERE id = :id", id=anna)
        shared = q("INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Sitzung', DATE '2026-02-01', 2) RETURNING id", t=tenant)
        training = q("INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Training', DATE '2026-02-03', 1) RETURNING id", t=tenant)

        def protocol(number: str, status: str, event_id):
            return q(
                "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status, event_id) "
                "VALUES (:t, :tpl, 1, :n, :n, DATE '2026-02-01', :s, :e) RETURNING id",
                t=tenant, tpl=template, n=number, s=status, e=event_id,
            )

        open_protocol = protocol("M-1", "vorbereitet", None)
        closed = protocol("M-2", "abgeschlossen", shared)
        duplicate = protocol("M-3", "geplant", shared)
        render_id = q("SELECT min(id) FROM render_type")
        element = q("INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'A') RETURNING id", p=open_protocol)
        attendance_type = q("SELECT id FROM element_type WHERE code = 'attendance'")
        matrix_type = q("SELECT id FROM element_type WHERE code = 'matrix'")
        entries = [{"participant_id": anna, "participant_name": "Anna Muster", "status": "absent"},
                   {"participant_id": beat, "participant_name": "Beat Keller", "status": "present"},
                   {"participant_id": None, "participant_name": "Altgast", "status": "late"}]
        matrix = {"rows": [{"id": "e", "row_type": "event"}, {"id": "a", "row_type": "9"}], "columns": [{"id": "c", "row_values": {
            "e": {"event_id": training},
            "a": {"embedded_block": {"element_type_id": 9, "configuration_snapshot_json": {"attendance_entries": [
                {"participant_id": anna_public, "participant_name": "Anna Muster", "status": "present"}]}}},
        }}]}
        for index, (type_id, config) in enumerate(((attendance_type, {"attendance_entries": entries}), (matrix_type, matrix))):
            conn.execute(text(
                "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
                "is_editable_snapshot, sort_index, configuration_snapshot_json) VALUES (:e, :et, :rt, 'B', true, :i, CAST(:c AS jsonb))"
            ), {"e": element, "et": type_id, "rt": render_id, "i": index, "c": json.dumps(config)})
        closed_element = q("INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'A') RETURNING id", p=closed)
        conn.execute(text(
            "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
            "is_editable_snapshot, sort_index, configuration_snapshot_json) VALUES (:e, :et, :rt, 'B', true, 0, CAST(:c AS jsonb))"
        ), {"e": closed_element, "et": attendance_type, "rt": render_id,
            "c": json.dumps({"attendance_entries": [{"participant_id": anna, "participant_name": "Anna Muster", "status": "absent"}]})})
    return {"tenant": tenant, "template": template, "anna": anna, "beat": beat, "shared": shared, "training": training,
            "open": open_protocol, "closed": closed, "duplicate": duplicate}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params)

        events = dict(q("SELECT id, event_id FROM protocol WHERE tenant_id = :t", t=ids["tenant"]).all())
        assert all(events.values())
        assert events[ids["closed"]] == ids["shared"] and events[ids["duplicate"]] not in (ids["shared"], None)
        open_event = events[ids["open"]]
        assert q("SELECT event_category_id, title FROM event WHERE id = :e", e=open_event).one() == (2, "M-1")
        rows = {r.participant_name_snapshot: r for r in q(
            "SELECT participant_id, participant_name_snapshot, status FROM event_attendance WHERE event_id = :e", e=open_event)}
        # Offenes Protokoll: Startwert «abwesend» = offen; gesetzte Status bleiben; Altgast nur mit Namen
        assert rows["Anna Muster"].status is None and rows["Beat Keller"].status == "present"
        assert rows["Altgast"].participant_id is None and rows["Altgast"].status == "late"
        closed = q("SELECT attendance_enabled, attendance_closed_at IS NOT NULL FROM event WHERE id = :e", e=ids["shared"]).one()
        # Termin mit abgeschlossenem Protokoll und offenem Duplikat: nach der Abspaltung ist es nur noch M-2
        assert tuple(closed) == (True, True)
        assert q("SELECT status FROM event_attendance WHERE event_id = :e AND participant_id = :p",
                 e=ids["shared"], p=ids["anna"]).scalar() == "absent"
        # Matrix-Spalte mit Termin (Q9)
        assert q("SELECT status FROM event_attendance WHERE event_id = :e AND participant_id = :p",
                 e=ids["training"], p=ids["anna"]).scalar() == "present"
        assert q("SELECT attendance_enabled FROM event WHERE id = :e", e=ids["training"]).scalar() is True
        # Recht für die Standardrollen, Trigger für neue Protokolle ohne Termin
        assert q("SELECT count(*) FROM tenant_role_permission rp JOIN tenant_role r ON r.id = rp.role_id "
                 "WHERE r.tenant_id = :t AND r.system_key = 'writer' AND rp.permission_key = 'attendance.manage'", t=ids["tenant"]).scalar() == 1
        new = q("INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
                "VALUES (:t, :tpl, 1, 'M-9', DATE '2026-05-01') RETURNING event_id", t=ids["tenant"], tpl=ids["template"]).scalar()
        assert new is not None
        q("DELETE FROM protocol WHERE protocol_number = 'M-9' AND tenant_id = :t", t=ids["tenant"])
        q("DELETE FROM event WHERE id = :e", e=new)


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1130") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
