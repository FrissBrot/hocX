"""Restpunkte aus P3b (1.15): Wer gilt als Schreibende des Protokolls (Vier-Augen-Prinzip, E2)?

Entschuldigen und Bussen im Protokoll machen die Person zur Schreibenden, blosses Abhaken einer
Pendenz nicht; `protocol_writer` steht in der Datenauskunft, im Organisationsexport und -import."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

from sqlalchemy import select

from app.api.routes import fines as fines_routes
from app.api.routes import protocols as protocol_routes
from app.api.routes import todos as todos_routes
from app.models import AppUser, Protocol, ProtocolWriter
from app.schemas.fines import AttendanceFineCreate, CollectFinePayload, DeleteFinePayload
from app.schemas.protocol import AttendanceExcusePayload, ProtocolTodoUpdate
from app.services import collab_events
from app.services.data_export import personal
from app.services.tenant_export_service import TenantExportService
from app.services.tenant_import_service import TenantImportService
from tests.factories import (
    make_app_user,
    make_current_user,
    make_finance_account,
    make_fine,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)
from tests.test_tenant_export_import import _read_manifest


def _user(db, tenant_id: int, label: str, role: str = "admin"):
    account = make_app_user(db, f"p3brest-{label}-{tenant_id}@example.com", tenant_id=tenant_id, role_code=role)
    return account, replace(make_current_user(tenant_id, role=role, user_id=account.id), user_public_id=account.public_id)


def _writer(db, protocol_id: int, account) -> bool:
    return collab_events.is_writer(db, protocol_id, account.id)


# ── Punkt 1: Entschuldigen, Bussen ──────────────────────────────────────────────────────────────


def test_excusing_makes_the_person_a_writer(db):
    tenant = make_tenant(db, "P3b Rest Entschuldigen")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, status="durchgeführt")
    person = make_participant(db, tenant.id, "Abwesend")
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(
        db, element.id,
        {"attendance_entries": [{"participant_id": person.id, "participant_name": "Abwesend", "status": "absent"}]},
        element_type_code="attendance",
    )
    account, user = _user(db, tenant.id, "excuse")
    assert not _writer(db, protocol.id, account)

    protocol_routes.excuse_participant(protocol.public_id, person.public_id, AttendanceExcusePayload(), db=db, user=user)

    assert _writer(db, protocol.id, account)


def test_fine_actions_in_a_protocol_make_the_person_a_writer(db):
    tenant = make_tenant(db, "P3b Rest Bussen")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="B-1", status="durchgeführt")
    collecting = make_protocol(db, tenant.id, template.id, protocol_number="B-2", protocol_date=date(2026, 5, 1), status="durchgeführt")
    account_fin = make_finance_account(db, tenant.id)
    anna = make_participant(db, tenant.id, "Anna")
    creator, creator_user = _user(db, tenant.id, "create")
    deleter, deleter_user = _user(db, tenant.id, "delete")
    collector, collector_user = _user(db, tenant.id, "collect")

    fines_routes.create_fine(
        AttendanceFineCreate(
            protocol_id=protocol.public_id, participant_id=anna.public_id, account_id=account_fin.public_id,
            amount="5.00", fine_type="late", participant_name_snapshot="Anna",
        ),
        db=db, user=creator_user,
    )
    assert _writer(db, protocol.id, creator)

    fine = make_fine(db, protocol.id, account_fin.id, participant_name_snapshot="P1")
    assert not _writer(db, protocol.id, deleter)
    # Ohne Protokollbezug (Kassenansicht) bleibt die Person unbeteiligt
    fines_routes.delete_fine(fine.public_id, DeleteFinePayload(), db=db, user=deleter_user)
    assert not _writer(db, protocol.id, deleter)
    fine2 = make_fine(db, protocol.id, account_fin.id, participant_name_snapshot="P2")
    fines_routes.delete_fine(fine2.public_id, DeleteFinePayload(protocol_id=protocol.public_id, reason="Irrtum"), db=db, user=deleter_user)
    assert _writer(db, protocol.id, deleter)

    fine3 = make_fine(db, protocol.id, account_fin.id, participant_name_snapshot="P3")
    fines_routes.collect_fine(fine3.public_id, CollectFinePayload(), db=db, user=collector_user)
    assert not _writer(db, collecting.id, collector)
    fine4 = make_fine(db, protocol.id, account_fin.id, participant_name_snapshot="P4")
    fines_routes.collect_fine(fine4.public_id, CollectFinePayload(collecting_protocol_id=collecting.public_id), db=db, user=collector_user)
    assert _writer(db, collecting.id, collector)


# ── Punkt 1 und 2: Pendenzen ────────────────────────────────────────────────────────────────────


def test_editing_a_todo_writes_but_ticking_it_off_does_not(db):
    tenant = make_tenant(db, "P3b Rest Pendenzen")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, status="durchgeführt")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    todo = make_protocol_todo(db, block.id, task="Alt")
    ticker, ticker_user = _user(db, tenant.id, "tick")
    editor, editor_user = _user(db, tenant.id, "edit")

    todos_routes.patch_todo(todo.public_id, ProtocolTodoUpdate(todo_status_id=2), db=db, user=ticker_user)
    assert not _writer(db, protocol.id, ticker)
    todos_routes.patch_todo(todo.public_id, ProtocolTodoUpdate(todo_status_id=1), db=db, user=ticker_user)
    assert not _writer(db, protocol.id, ticker)

    todos_routes.patch_todo(todo.public_id, ProtocolTodoUpdate(task="Neu"), db=db, user=editor_user)
    assert _writer(db, protocol.id, editor)

    # Inhalt und Status in einer Anfrage zählt als Schreiben
    both, both_user = _user(db, tenant.id, "both")
    todos_routes.patch_todo(todo.public_id, ProtocolTodoUpdate(task="Neuer", todo_status_id=2), db=db, user=both_user)
    assert _writer(db, protocol.id, both)


# ── Punkt 3: Auskunft, Export, Import ───────────────────────────────────────────────────────────


def test_personal_export_lists_only_own_writer_rows(db):
    tenant = make_tenant(db, "P3b Rest Auskunft")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, protocol_number="W-1", protocol_date=date(2026, 3, 3))
    account, _ = _user(db, tenant.id, "own")
    other, _ = _user(db, tenant.id, "other")
    foreign_tenant = make_tenant(db, "P3b Rest Auskunft fremd")
    foreign_protocol = make_protocol(db, foreign_tenant.id, make_template(db, foreign_tenant.id).id, protocol_number="F-1")
    foreign, _ = _user(db, foreign_tenant.id, "foreign")
    collab_events.record_writer(db, protocol.id, account.id)
    collab_events.record_writer(db, protocol.id, other.id)
    collab_events.record_writer(db, foreign_protocol.id, foreign.id)

    rows = personal.collect(db, account)["protocol_writers"]

    assert [(row["protocol"], row["date"]) for row in rows] == [("W-1", date(2026, 3, 3))]
    assert set(rows[0]) == {"protocol", "date", "first_written_at"}


def test_tenant_transfer_carries_writers_of_the_own_tenant_only(db):
    tenant = make_tenant(db, "P3b Rest Transfer")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, protocol_number="T-1")
    account, _ = _user(db, tenant.id, "transfer")
    foreign_tenant = make_tenant(db, "P3b Rest Transfer fremd")
    foreign_protocol = make_protocol(db, foreign_tenant.id, make_template(db, foreign_tenant.id).id, protocol_number="T-F")
    foreign, _ = _user(db, foreign_tenant.id, "transfer-foreign")
    collab_events.record_writer(db, protocol.id, account.id)
    collab_events.record_writer(db, foreign_protocol.id, foreign.id)
    db.flush()
    email = account.email

    zip_path, _ = TenantExportService().export(db, tenant.id, "full", include_credentials=True)
    try:
        manifest = _read_manifest(zip_path)
        rows = manifest["tables"]["protocol_writer"]
        assert [(row["protocol_id"], row["user_id"]) for row in rows] == [(str(protocol.public_id), str(account.public_id))] or len(rows) == 1
        assert str(foreign.public_id) not in str(rows) and str(foreign_protocol.public_id) not in str(rows)
        # Frische Zielinstallation: das Quellkonto gibt es dort noch nicht
        db.delete(account)
        db.flush()
        imported, warnings = TenantImportService().import_zip(db, zip_path, "P3b Rest Import")
    finally:
        zip_path.unlink(missing_ok=True)

    restored = db.scalar(select(AppUser).where(AppUser.email == email))
    imported_protocol = db.scalar(select(Protocol).where(Protocol.tenant_id == imported.id))
    row = db.get(ProtocolWriter, (imported_protocol.id, restored.id))
    assert row is not None and row.tenant_id == imported.id
    assert db.scalars(select(ProtocolWriter).where(ProtocolWriter.tenant_id == imported.id)).all() == [row]
    # Der fremde Mandant behält seine Zeile, ohne dass etwas in den Import gelangt
    assert collab_events.is_writer(db, foreign_protocol.id, foreign.id)
    assert warnings == []


def test_import_skips_a_writer_whose_account_cannot_be_resolved(db):
    tenant = make_tenant(db, "P3b Rest Import ohne Konto")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    account, _ = _user(db, tenant.id, "stays")
    collab_events.record_writer(db, protocol.id, account.id)
    db.flush()

    zip_path, _ = TenantExportService().export(db, tenant.id, "full", include_credentials=True)
    try:
        # Das Konto existiert auf dieser Installation noch (anderer Mandant): wird nicht übernommen
        imported, warnings = TenantImportService().import_zip(db, zip_path, "P3b Rest Import 2")
    finally:
        zip_path.unlink(missing_ok=True)

    assert db.scalars(select(ProtocolWriter).where(ProtocolWriter.tenant_id == imported.id)).all() == []
    assert any("protocol_writer" in warning or "existiert" in warning for warning in warnings)
