"""Vereinsexport und Personen-Auskunft enthalten bewusst alle Pendenzen (Entscheid Querreview 1.14,
10.12.2026): Administrationswerkzeug bzw. Auskunft über eigene Daten - nicht die Sichtbarkeitsregel
einer Person. Pendenzen fremder Mandanten nie."""
from __future__ import annotations

from datetime import date

from app.services.data_export import personal, tenant as tenant_export
from tests.factories import (
    make_app_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)


def _org(db):
    org = make_tenant(db, "Export Pendenzen")
    template = make_template(db, org.id)
    person = make_app_user(db, "export-pendenz@example.com", tenant_id=org.id)
    # Entwurf (ohne «Entwürfe ansehen» nicht lesbar) mit Pendenz der Person
    draft = make_protocol(db, org.id, template.id, protocol_number="E-1", protocol_date=date(2026, 12, 1), status="durchgeführt")
    block = make_protocol_element_block(db, make_protocol_element(db, draft.id).id, {}, element_type_code="todo")
    in_draft = make_protocol_todo(db, block.id, task="Aus dem Entwurf")
    in_draft.assigned_participant_id = person.id
    # Pendenz ohne Protokoll ohne Bezug zur Person (für sie unsichtbar)
    make_protocol_todo(db, None, task="Unsichtbar fuer alle ohne Recht", tenant_id=org.id)
    other = make_tenant(db, "Export Pendenzen Fremd")
    make_protocol_todo(db, None, task="Fremd", tenant_id=other.id)
    db.flush()
    return org, person


def test_tenant_export_contains_all_todos_of_the_tenant_only(db):
    org, _person = _org(db)
    sheet = tenant_export._todos(db, org.id, "de", {})
    tasks = {row[0] for row in sheet.rows}
    assert {"Aus dem Entwurf", "Unsichtbar fuer alle ohne Recht"} <= tasks
    assert "Fremd" not in tasks


def test_personal_export_contains_own_todos_also_from_drafts(db):
    org, person = _org(db)
    tasks = {row["task"] for row in personal.collect(db, person)["todos"]}
    assert tasks == {"Aus dem Entwurf"}
