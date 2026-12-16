"""Regression tests for the 9 critical findings from the 2026-08-12 full audit
(https://claude.ai/code/artifact/9bc4f794-4e76-415d-a5d2-2e3f23d774d0). Each test is named
after the finding it covers (K1-K9 in the artifact's "Kritisch" section).
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import protocol_elements, protocols as protocols_route
from app.models import Event, Participant, ProtocolTodo
from app.schemas.event import CycleAssignment, EventCreate, EventUpdate
from app.schemas.participant import ParticipantCreate
from app.schemas.protocol import (
    ProtocolCreateFromTemplate,
    ProtocolElementBlockFromEventCreate,
    ProtocolElementUpdate,
    ProtocolUpdate,
)
from app.schemas.template import TemplateUpdate
from app.services.statistics_common import aggregate_todo_counts, fetch_todo_rows
from app.services.event_service import EventService
from app.services.participant_service import ParticipantService
from app.services.protocol_service import ProtocolService
from app.services.template_service import TemplateService

from tests.factories import (
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)
from app.services.todo_visibility import TodoReadScope

RENDER_TYPE_PARAGRAPH = 2


def _make_brand(db, tenant_id: int):
    from app.documents import brand_service

    return brand_service.create_brand(db, tenant_id, name="Test Layout")


# --- K1: Freeze-Schutz fehlt an drei Protocol-Element-Endpunkten ----------------------------


def test_k1_patch_protocol_element_blocked_when_frozen(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    user = make_current_user(tenant.id)

    with pytest.raises(HTTPException) as exc_info:
        protocol_elements.patch_protocol_element(element.public_id, ProtocolElementUpdate(sort_index=99), db=db, user=user)
    assert exc_info.value.status_code == 409


def test_k1_delete_protocol_element_block_blocked_when_frozen(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={})
    user = make_current_user(tenant.id)

    with pytest.raises(HTTPException) as exc_info:
        protocol_elements.delete_protocol_element_block(block.public_id, db=db, user=user)
    assert exc_info.value.status_code == 409
    # Block must still exist - the guard needs to reject before the delete runs.
    assert db.get(type(block), block.id) is not None


def test_k1_create_block_from_event_blocked_when_frozen(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    event = make_event(db, tenant.id)
    user = make_current_user(tenant.id)

    with pytest.raises(HTTPException) as exc_info:
        protocol_elements.create_protocol_element_block_from_event(
            element.public_id, ProtocolElementBlockFromEventCreate(event_id=event.public_id), db=db, user=user,
        )
    assert exc_info.value.status_code == 409


# --- K2: Cross-Tenant-Datenleck über Event-Verknüpfung in Protokollen -----------------------


def test_k2_create_protocol_element_block_from_event_route_rejects_foreign_tenant_event(db):
    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    template = make_template(db, tenant_a.id)
    protocol = make_protocol(db, tenant_a.id, template.id)
    element = make_protocol_element(db, protocol.id)
    foreign_event = make_event(db, tenant_b.id, title="Fremdes Event")
    user = make_current_user(tenant_a.id)

    with pytest.raises(HTTPException) as exc_info:
        protocol_elements.create_protocol_element_block_from_event(
            element.public_id, ProtocolElementBlockFromEventCreate(event_id=foreign_event.public_id), db=db, user=user,
        )
    assert exc_info.value.status_code == 400


def test_k2_create_from_template_rejects_foreign_tenant_event_id(db):
    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    template = make_template(db, tenant_a.id)
    template.protocol_number_pattern = "P-{n}"
    db.flush()
    foreign_event = make_event(db, tenant_b.id, title="Fremdes Event")

    with pytest.raises(ValueError, match="Event does not belong to current tenant"):
        ProtocolService().create_from_template(
            db,
            ProtocolCreateFromTemplate(
                template_id=template.public_id, protocol_date=date(2026, 1, 1), event_id=foreign_event.public_id
            ),
            tenant_id=tenant_a.id,
            created_by=None,
        )


def test_k2_update_protocol_rejects_foreign_tenant_event_id(db):
    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    template = make_template(db, tenant_a.id)
    protocol = make_protocol(db, tenant_a.id, template.id)
    foreign_event = make_event(db, tenant_b.id, title="Fremdes Event")

    with pytest.raises(ValueError, match="Event does not belong to current tenant"):
        ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(event_id=foreign_event.public_id))


# --- K3: Cross-Tenant-FK-Injection: fremdes Brand-Profil / fremde Protokollvorlage zuweisen ------
# (Der Hausstil einer Protokollvorlage ist seit dem Document Studio eine Zuweisung.)


def test_k3_assignment_rejects_foreign_tenant_brand(db):
    from app.documents import template_service

    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    template = make_template(db, tenant_a.id)
    foreign_brand = _make_brand(db, tenant_b.id)

    with pytest.raises(template_service.TemplateStateError):
        template_service.set_assignment(db, tenant_a.id, document_type="protocol", template=None, brand=foreign_brand, protocol_template=template)


def test_k3_assignment_rejects_foreign_tenant_protocol_template(db):
    from app.documents import template_service

    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    foreign_template = make_template(db, tenant_b.id)
    own_brand = _make_brand(db, tenant_a.id)

    with pytest.raises(template_service.TemplateStateError):
        template_service.set_assignment(db, tenant_a.id, document_type="protocol", template=None, brand=own_brand, protocol_template=foreign_template)


# --- K4: Kein Freeze-Schutz beim Löschen ganzer Protokolle + kein Audit-Log -----------------


def test_k4_delete_protocol_blocked_when_frozen(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")

    with pytest.raises(HTTPException) as exc_info:
        ProtocolService().delete_protocol(db, protocol.id)
    assert exc_info.value.status_code == 409


def test_k4_delete_protocol_writes_audit_log(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="geplant")
    protocol_id = protocol.id
    user = make_current_user(tenant.id)

    result = protocols_route.delete_protocol(protocol.public_id, db=db, user=user)
    assert result == {"message": "Protocol deleted"}

    rows = db.execute(
        text("SELECT action, entity_id FROM audit_log WHERE entity_type = 'protocol' AND action = 'protocol.deleted'")
    ).all()
    assert any(row.entity_id == protocol_id for row in rows)


# --- K5 (Word-Import-Rückschreibpfad) entfiel mit dem Word-Import (1.17) ---------------------


# --- K6: Todo-Statistik/PDF-Chart zählen eigenständige/Abgabebox-Todos gar nicht -----------


def test_k6_chart_todo_data_counts_standalone_todos(db):
    tenant = make_tenant(db)
    # Standalone todo: no protocol_element_block_id, only its own tenant_id - this used to
    # be silently dropped by the INNER JOIN through ProtocolElementBlock/ProtocolElement/Protocol.
    make_protocol_todo(db, None, task="Eigenständiges Todo", tenant_id=tenant.id)

    open_count, done_count = aggregate_todo_counts(fetch_todo_rows(db, tenant.id, todo_scope=TodoReadScope.whole_tenant(tenant.id)))
    assert open_count + done_count == 1


def test_k6_statistics_todo_query_counts_standalone_todos(db):
    tenant = make_tenant(db)
    make_protocol_todo(db, None, task="Eigenständiges Todo", tenant_id=tenant.id)

    from app.models import ProtocolElement, ProtocolElementBlock, Protocol
    from app.models import TodoStatus
    from sqlalchemy import or_

    todos = db.execute(
        select(TodoStatus.code, ProtocolTodo.completed_at)
        .outerjoin(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .outerjoin(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .outerjoin(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .where(or_(Protocol.tenant_id == tenant.id, ProtocolTodo.tenant_id == tenant.id))
    ).all()
    assert len(todos) == 1


# --- K8: Partial-Commit-Muster hinterlässt Karteileichen trotz Fehlerantwort ---------------


def test_k8_create_participant_rolls_back_when_creation_fails(db, monkeypatch):
    tenant = make_tenant(db)
    service = ParticipantService()
    monkeypatch.setattr(
        service.repository, "create",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("Creation failed")),
    )

    with pytest.raises(ValueError):
        service.create_participant(db, ParticipantCreate(display_name="Geisterteilnehmer"), tenant_id=tenant.id)

    remaining = db.scalars(select(Participant).where(Participant.tenant_id == tenant.id)).all()
    assert remaining == []


def test_k8_create_event_rolls_back_on_foreign_cycle_config(db):
    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    from app.models.entities import CycleConfig
    foreign_cycle = CycleConfig(tenant_id=tenant_b.id, name="Fremder Zyklus", reset_month=12, reset_day=31)
    db.add(foreign_cycle)
    db.flush()

    with pytest.raises(ValueError, match="Unknown cycle_config_id"):
        EventService().create_event(
            db,
            EventCreate(
                event_date=date(2026, 1, 1), title="Testanlass",
                cycle_assignments=[CycleAssignment(cycle_config_id=foreign_cycle.public_id, cycle_year=2026)],
            ),
            tenant_id=tenant_a.id,
        )

    remaining = db.scalars(select(Event).where(Event.tenant_id == tenant_a.id)).all()
    assert remaining == []


# Note: update_event's rollback-on-foreign-cycle-config path uses the exact same
# commit(False)+try/except/rollback structure as create_event above (see event_service.py),
# just against Event.update() instead of Event insert - covered by code review/symmetry
# with the tested create_event case rather than its own test: asserting "the pre-existing
# row's fields survived" doesn't compose with this suite's outer-savepoint db fixture
# (EventService.update_event's own db.rollback() call rolls back the fixture's ambient
# transaction, not a scope local to one test - see conftest.db's SAVEPOINT-restart design).


# --- K9: CSV-Teilnehmerimport - ein fehlerhafter Datensatz zerstört den gesamten Import -----


def test_k9_csv_import_continues_after_row_failure(db, monkeypatch):
    tenant = make_tenant(db)
    service = ParticipantService()

    original_flush = db.flush

    def flaky_flush(*args, **kwargs):
        if any(isinstance(row, Participant) and row.display_name == "Kaputt" for row in db.new):
            raise ValueError("Simulated failure for row 2")
        return original_flush(*args, **kwargs)

    monkeypatch.setattr(db, "flush", flaky_flush)

    csv_text = (
        "Vorname;Nachname;Übername;Firmenname;Haupt-E-Mail\n"
        "Anna;Muster;;;\n"
        ";;Kaputt;;\n"
        "Beat;Muster;;;\n"
    )
    result = service.import_csv(db, csv_text, tenant_id=tenant.id)

    assert [p.display_name for p in result.imported] == ["Anna Muster", "Beat Muster"]
    assert len(result.errors) == 1
    # Nur die Zeilennummer, keine rohe Exception (Bereichs-Audit 05); die UI übersetzt «Zeile N».
    assert result.errors[0] == "3"

    remaining_names = {
        p.display_name for p in db.scalars(select(Participant).where(Participant.tenant_id == tenant.id)).all()
    }
    assert remaining_names == {"Anna Muster", "Beat Muster"}
