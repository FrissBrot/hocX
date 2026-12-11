"""Fix-Paket P3b (1.15): Protokolle, Pendenzen, Dokumente, Finanzen nach den Entscheiden.

E1 (F-20) Anliegen beim Löschen eines Protokolls, E2 (F-118) Vier-Augen nach Schreibenden,
E12 (F-83, F-283) Versionsprüfung bei Termin-Rollen und Buchungen, E5-Nachtrag Bussen aus Entwürfen."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.api.routes.protocols import _ensure_can_approve
from app.documents.context import BuildContext
from app.documents.providers import finance as finance_provider
from app.models import AgendaItem, FinanceTransaction, Tenant
from app.repositories.finance_repository import FinanceConflictError, FinanceRepository
from app.repositories.fines_repository import FinesRepository
from app.schemas.event import EventUpdate
from app.schemas.finance import FinanceTransactionUpdate
from app.services import collab_events, deletion_service
from app.services.agenda_item_service import AgendaItemService, Schedule
from app.services.event_service import EventService, StaleEventVersionError
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_finance_account,
    make_fine,
    make_participant,
    make_protocol,
    make_template,
    make_tenant,
)


# ── E1 / F-20: Anliegen beim Löschen eines Protokolls ─────────────────────────────────────────


def test_deleting_a_protocol_deletes_editor_items_and_releases_submitted_ones(db):
    tenant = make_tenant(db, "E1 Anliegen")
    template = make_template(db, tenant.id)
    doomed = make_protocol(db, tenant.id, template.id, protocol_number="D-1", protocol_date=date(2026, 3, 1), status="durchgeführt")
    next_one = make_protocol(db, tenant.id, template.id, protocol_number="D-2", protocol_date=date(2026, 4, 1))
    service = AgendaItemService()

    in_editor = service.create_in_protocol(db, protocol=doomed, protocol_element=None, title="Im Editor", body=None, created_by=None)
    assert in_editor.origin == "editor"
    submitted = service.create(
        db, tenant_id=tenant.id, template=template, template_element_id=None, title="Eingereicht", body=None,
        schedule=Schedule("next_meeting"), created_by=None, today=date(2026, 2, 1),
    )
    submitted.protocol_id = doomed.id  # beim Durchführen gebunden
    db.flush()
    # Im Editor erfasst, dann vertagt: wartet wie ein eingereichtes Anliegen (hängt nicht mehr am Protokoll)
    postponed = service.create_in_protocol(db, protocol=doomed, protocol_element=None, title="Vertagt", body=None, created_by=None)
    service.postpone(db, postponed, Schedule("next_meeting"), today=date(2026, 2, 1))
    assert postponed.origin == "submitted"
    ids = (in_editor.id, submitted.id, postponed.id)

    deletion_service.delete_protocol(db, doomed, delete_file_ids=None, actor_user_id=None)
    db.expire_all()

    assert db.get(AgendaItem, ids[0]) is None
    released = db.get(AgendaItem, ids[1])
    assert released is not None and released.protocol_id is None
    assert service.target_protocol_ids(db, [released.id])[released.id] == next_one.id
    assert db.get(AgendaItem, ids[2]) is not None


# ── E2 / F-118: Vier-Augen nach Schreibenden ──────────────────────────────────────────────────


def _four_eyes_tenant(db, name: str) -> Tenant:
    tenant = make_tenant(db, name)
    tenant.four_eyes_protocols = True
    db.flush()
    return tenant


def test_content_writers_are_recorded_and_may_not_close(db):
    tenant = _four_eyes_tenant(db, "E2 Schreibende")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    writer = make_app_user(db, "e2-writer@example.com", tenant_id=tenant.id, role_code="admin")
    status_only = make_app_user(db, "e2-status@example.com", tenant_id=tenant.id, role_code="admin")
    submitter = make_app_user(db, "e2-agenda@example.com", tenant_id=tenant.id, role_code="admin")

    collab_events.note_change(db, protocol.id, "text", actor_user_id=writer.id)
    collab_events.note_change(db, protocol.id, "status", actor_user_id=status_only.id)
    collab_events.note_change(db, protocol.id, "agenda_items", actor_user_id=submitter.id, writes_content=False)
    db.commit()

    assert collab_events.is_writer(db, protocol.id, writer.id)
    assert not collab_events.is_writer(db, protocol.id, status_only.id)
    assert not collab_events.is_writer(db, protocol.id, submitter.id)

    with pytest.raises(HTTPException) as blocked:
        _ensure_can_approve(db, make_current_user(tenant.id, role="admin", user_id=writer.id), protocol)
    assert blocked.value.status_code == 403
    assert blocked.value.detail["code"] == "four_eyes_required"
    _ensure_can_approve(db, make_current_user(tenant.id, role="admin", user_id=status_only.id), protocol)
    # Inhalt und Abschluss in derselben Anfrage: zählt ebenfalls als schreibend
    with pytest.raises(HTTPException):
        _ensure_can_approve(db, make_current_user(tenant.id, role="admin", user_id=status_only.id), protocol, writes_content=True)


def test_inherited_author_of_an_automatic_followup_may_close_it(db):
    """Das automatische Folgeprotokoll übernimmt created_by, zählt die Person aber nicht als schreibend."""
    tenant = _four_eyes_tenant(db, "E2 Folgeprotokoll")
    template = make_template(db, tenant.id)
    author = make_app_user(db, "e2-author@example.com", tenant_id=tenant.id, role_code="admin")
    followup = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    followup.created_by = author.id
    db.flush()
    _ensure_can_approve(db, make_current_user(tenant.id, role="admin", user_id=author.id), followup)

    collab_events.record_writer(db, followup.id, author.id)
    with pytest.raises(HTTPException):
        _ensure_can_approve(db, make_current_user(tenant.id, role="admin", user_id=author.id), followup)


def test_writer_rows_stay_in_their_tenant(db):
    tenant = make_tenant(db, "E2 Mandant A")
    other = make_tenant(db, "E2 Mandant B")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    foreign_user = make_app_user(db, "e2-foreign@example.com", tenant_id=other.id)
    collab_events.record_writer(db, protocol.id, foreign_user.id)
    tenant_ids = db.execute(text("SELECT tenant_id FROM protocol_writer WHERE protocol_id = :p"), {"p": protocol.id}).scalars().all()
    # Die Zeile gehört dem Mandanten des Protokolls, nie dem der Person
    assert tenant_ids == [tenant.id]


# ── E12 / F-283: Buchungen ────────────────────────────────────────────────────────────────────


def test_stale_booking_version_is_rejected_and_current_one_bumps(db):
    tenant = make_tenant(db, "E12 Kasse")
    account = make_finance_account(db, tenant.id)
    tx = FinanceTransaction(account_id=account.id, amount=10, description="Znüni", transaction_date=date(2026, 3, 1))
    db.add(tx)
    db.flush()
    repo = FinanceRepository()

    first = repo.update_transaction(db, tx.id, tenant.id, FinanceTransactionUpdate(description="Zmittag", lock_version=1))
    assert first.lock_version == 2
    with pytest.raises(FinanceConflictError) as stale:
        repo.update_transaction(db, tx.id, tenant.id, FinanceTransactionUpdate(description="Zvieri", lock_version=1))
    assert stale.value.code == "stale_version"
    # Ohne Angabe (ältere Clients) wie bisher
    assert repo.update_transaction(db, tx.id, tenant.id, FinanceTransactionUpdate(description="Znacht")).lock_version == 3


# ── E12 / F-83: Termin-Rollen ─────────────────────────────────────────────────────────────────


def test_whole_role_list_on_a_changed_event_is_rejected_but_merges_still_work(db):
    tenant = make_tenant(db, "E12 Termin")
    event = make_event(db, tenant.id)
    anna, ben = make_participant(db, tenant.id, "Anna"), make_participant(db, tenant.id, "Ben")
    service = EventService()

    updated = service.update_event(db, event.id, EventUpdate(organizer_ids=[anna.public_id], lock_version=1))
    assert updated.lock_version == 2 and updated.organizer_ids == [anna.id]

    # Veralteter Stand, ganze Liste ohne Ausgangsstand: würde Anna überschreiben
    with pytest.raises(StaleEventVersionError) as stale:
        service.update_event(db, event.id, EventUpdate(organizer_ids=[ben.public_id], lock_version=1))
    assert stale.value.current_lock_version == 2

    # Mit Ausgangsstand wird zusammengeführt, auch auf veraltetem Stand
    merged = service.update_event(
        db, event.id, EventUpdate(organizer_ids=[ben.public_id], role_ids_base={"organizer_ids": []}, lock_version=1)
    )
    assert merged.organizer_ids == [anna.id, ben.id]
    assert merged.lock_version == 3


# ── E5-Nachtrag: Bussen aus Entwürfen ─────────────────────────────────────────────────────────


def test_open_protocol_marks_draft_fines_and_pdf_leaves_them_out(db):
    tenant = make_tenant(db, "E5 Nachtrag")
    template = make_template(db, tenant.id)
    account = make_finance_account(db, tenant.id)
    draft = make_protocol(db, tenant.id, template.id, protocol_number="E-1", protocol_date=date(2026, 3, 1), status="durchgeführt")
    closed = make_protocol(db, tenant.id, template.id, protocol_number="A-1", protocol_date=date(2026, 3, 8), status="abgeschlossen")
    current = make_protocol(db, tenant.id, template.id, protocol_number="O-1", protocol_date=date(2026, 4, 1), status="vorbereitet")
    make_fine(db, draft.id, account.id, participant_name_snapshot="Aus Entwurf")
    make_fine(db, closed.id, account.id, participant_name_snapshot="Aus Abschluss")

    editor = FinesRepository().list_pending_fines_for_protocol(db, current.id, tenant.id)
    assert {item.participant_name_snapshot: item.origin_draft for item in editor} == {"Aus Entwurf": True, "Aus Abschluss": False}
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    names = [row.cells[0].v for group in finance_provider.protocol_fines(ctx, current).groups for row in group.rows]
    assert names == ["Aus Abschluss"]
