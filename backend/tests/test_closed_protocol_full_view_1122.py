"""Nutzerentscheide 1.12.2 (Berechtigungs-Konsistenz):

1. Abgeschlossene Protokolle sehen alle mit «Sitzungen ansehen» vollständig - Bussen, Finanzen und das
   automatische Protokoll-PDF (keine eingeschränkte Fassung). Für nicht abgeschlossene Protokolle gilt
   weiter die Entwurfsregel; Kontaktdaten/Rollen der Mitglieder bleiben an die eigenen Rechte gebunden.
2. «Meine Aufgaben» ohne «Sitzungen ansehen»: eigene Pendenzen ohne Protokoll bleiben sichtbar.
3. Warnung beim Zuweisen: je Person nur can_see (Rechte-Details nur mit access.manage).
"""
from __future__ import annotations

import secrets
import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import documents as document_routes
from app.api.routes import finance as finance_routes
from app.api.routes import fines as fine_routes
from app.api.routes import participants as participant_routes
from app.api.routes import protocols as protocol_routes
from app.api.routes import todos as todo_routes
from app.core.storage import MAIN, get_object_store
from app.documents.service import FULL_VIEW, DocumentRequest, closed_protocol_full_view
from app.models import DocumentExport, DocumentRegistry, StoredFile
from app.services.access_service import AccessService
from tests.factories import (
    assign_roles,
    grant_tenant_feature,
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

READER = frozenset({"meetings.read", "todos.complete_own"})


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))


def _pdf(
    db, protocol, view: str, *, access: list[str] | None = None, created_by: int | None = None, personal: bool = False, registry_status: str | None = "abgeschlossen",
    tenant_wide: bool = False,
) -> StoredFile:
    key = f"exports/generated/{secrets.token_hex(6)}.pdf"
    get_object_store().put_bytes(db, MAIN, key, secrets.token_bytes(16), content_type="application/pdf")
    stored = StoredFile(tenant_id=protocol.tenant_id, original_name="p.pdf", mime_type="application/pdf", storage_path=key, scan_status="clean")
    db.add(stored)
    db.flush()
    options = {"options": DocumentRequest().options.model_dump(mode="json"), "view": view, "access": access or ["finance", "writer"], "access_version": 2}
    if personal:
        options["personal"] = True
    if tenant_wide:
        options["tenant_wide"] = True
    export = DocumentExport(
        tenant_id=protocol.tenant_id, protocol_id=protocol.id, document_type="protocol", title="Sitzung",
        stored_file_id=stored.id, language="de", content_hash="c", design_hash="d", options_json=options, created_by=created_by,
    )
    db.add(export)
    db.flush()
    # Register: das finale PDF steht als «abgeschlossen» (persönliche/eingeschränkte Fassungen ohne Status)
    db.add(DocumentRegistry(public_id=export.public_id, tenant_id=protocol.tenant_id, sha256=secrets.token_hex(32),
                            document_type="protocol", title="Sitzung", status_code=registry_status, source_public_id=protocol.public_id))
    db.flush()
    return stored


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Verein Vollsicht", legacy_reader=False)
    other = make_tenant(db, "Verein Fremd", legacy_reader=False)
    template = make_template(db, tenant.id)
    closed = make_protocol(db, tenant.id, template.id, protocol_number="V-1", protocol_date=date(2026, 3, 1), status="abgeschlossen")
    draft = make_protocol(db, tenant.id, template.id, protocol_number="V-2", protocol_date=date(2026, 4, 1), status="durchgeführt")
    me = make_participant(db, tenant.id, "Lea Leserin")
    reader = make_current_user(tenant.id, user_id=me.id, permissions=READER)
    return {"tenant": tenant, "other": other, "template": template, "closed": closed, "draft": draft, "me": me, "reader": reader}


# ── 1. Abgeschlossene Protokolle vollständig ─────────────────────────────────────────────────

def test_reader_gets_the_full_pdf_of_a_closed_protocol(db, org):
    full = _pdf(db, org["closed"], FULL_VIEW)  # Auto-PDF: alle Bussen, Kontostand
    AccessService().ensure_can_read_stored_file(db, org["reader"], full.id)

    listed = protocol_routes.list_protocols(q=None, status_filter=None, skip=0, limit=100, db=db, user=org["reader"])
    row = next(item for item in listed if item.id == org["closed"].public_id)
    assert row.latest_pdf_url == f"/api/stored-files/{full.public_id}/content"

    exports = document_routes.list_document_exports(protocol_id=org["closed"].public_id, document_type=None, limit=20, offset=0, db=db, user=org["reader"])
    assert [item.generated_file_id for item in exports] == [full.public_id]


def test_draft_rule_still_applies_to_open_protocols(db, org):
    full = _pdf(db, org["draft"], FULL_VIEW)
    # Mit «Entwürfe ansehen», aber ohne Bussen-/Finanzrechte: das volle PDF eines offenen Protokolls nicht
    kassier_like = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER | {"meetings.read_drafts"})
    with pytest.raises(HTTPException) as exc:
        AccessService().ensure_can_read_stored_file(db, kassier_like, full.id)
    assert exc.value.status_code == 404


def test_personal_pdf_and_contact_data_stay_protected_after_close(db, org):
    other = make_participant(db, org["tenant"].id, "Max Andere")
    personal = _pdf(db, org["closed"], f"user:{other.id}", created_by=other.id, personal=True)
    contacts = _pdf(db, org["closed"], FULL_VIEW, access=["writer", "contacts"], created_by=other.id)
    for stored in (personal, contacts):
        with pytest.raises(HTTPException) as exc:
            AccessService().ensure_can_read_stored_file(db, org["reader"], stored.id)
        assert exc.value.status_code == 404
    # Kontaktdaten aller sind «vertraulich» (K3): das Recht allein genügt nicht, die Clearance muss reichen
    internal = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER | {"participants.read", "participants.contacts"}, max_classification=1)
    with pytest.raises(HTTPException):
        AccessService().ensure_can_read_stored_file(db, internal, contacts.id)
    with_contacts = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER | {"participants.read", "participants.contacts"}, max_classification=2)
    AccessService().ensure_can_read_stored_file(db, with_contacts, contacts.id)


def test_only_the_final_pdf_without_tenant_wide_data_is_shared(db, org):
    # PDF aus der Entwurfszeit (Register ohne «abgeschlossen»): weiter nur in der eigenen Sicht
    draft_era = _pdf(db, org["closed"], FULL_VIEW, registry_status="durchgeführt")
    # Finales PDF mit mandantenweiter Mitgliederliste bzw. Finanzübersicht: nur mit denselben Rechten
    members = _pdf(db, org["closed"], FULL_VIEW, access=["writer"], tenant_wide=True)
    finances = _pdf(db, org["closed"], FULL_VIEW, access=["finance"], tenant_wide=True)
    images = _pdf(db, org["closed"], FULL_VIEW, access=["files"])
    for stored in (draft_era, members, finances, images):
        with pytest.raises(HTTPException):
            AccessService().ensure_can_read_stored_file(db, org["reader"], stored.id)
    exports = document_routes.list_document_exports(protocol_id=org["closed"].public_id, document_type=None, limit=20, offset=0, db=db, user=org["reader"])
    assert exports == []
    full_rights = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER | {"finances.read", "participants.manage", "files.read"}, max_classification=2)
    for stored in (members, finances, images):
        AccessService().ensure_can_read_stored_file(db, full_rights, stored.id)


def test_foreign_tenant_never_sees_the_closed_pdf(db, org):
    full = _pdf(db, org["closed"], FULL_VIEW)
    foreign = make_current_user(org["other"].id, role="admin")
    with pytest.raises(HTTPException):
        AccessService().ensure_can_read_stored_file(db, foreign, full.id)


def test_document_build_uses_full_view_only_for_closed_readable_protocols(db, org):
    assert closed_protocol_full_view(db, org["reader"], org["closed"], "protocol") is True
    assert closed_protocol_full_view(db, org["reader"], org["closed"], "invitation") is False
    assert closed_protocol_full_view(db, org["reader"], org["draft"], "protocol") is False
    foreign = make_current_user(org["other"].id, role="admin")
    assert closed_protocol_full_view(db, foreign, org["closed"], "protocol") is False


def test_fines_of_closed_protocol_for_every_reader(db, org):
    account = make_finance_account(db, org["tenant"].id)
    make_fine(db, org["closed"].id, account.id, participant_name_snapshot="Max Andere")
    make_fine(db, org["draft"].id, account.id, participant_name_snapshot="Max Andere")
    reader = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER)
    fines = fine_routes.list_protocol_fines(org["closed"].public_id, db=db, user=reader)
    assert [fine.participant_name_snapshot for fine in fines] == ["Max Andere"]

    # Offenes Protokoll: weiter nur mit reports.personal
    drafts = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER | {"meetings.read_drafts"})
    with pytest.raises(HTTPException) as exc:
        fine_routes.list_protocol_fines(org["draft"].public_id, db=db, user=drafts)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        fine_routes.list_protocol_fines(org["draft"].public_id, db=db, user=reader)
    assert exc.value.status_code == 404  # Entwurf ohne Leserecht: wie unbekannt


def test_finance_view_of_closed_protocol(db, org):
    shown = make_finance_account(db, org["tenant"].id, name="Lagerkasse")
    make_finance_account(db, org["tenant"].id, name="Geheimkonto")
    element = make_protocol_element(db, org["closed"].id)
    make_protocol_element_block(db, element.id, {"finance_account_id": shown.id, "finance_balance_date": "protocol_date"}, element_type_code="finance_balance")
    make_protocol_element_block(db, element.id, {"finance_account_id": shown.id, "finance_filter_type": "this_year"}, sort_index=1, element_type_code="finance_transactions")
    from app.models import FinanceTransaction
    db.add_all([
        FinanceTransaction(account_id=shown.id, amount=10, description="Beitrag", transaction_date=date(2026, 2, 1)),
        FinanceTransaction(account_id=shown.id, amount=5, description="Vorjahr", transaction_date=date(2025, 2, 1)),
    ])
    db.flush()
    view = finance_routes.get_protocol_finance_view(org["closed"].public_id, db=db, user=org["reader"])
    assert [account.name for account in view.accounts] == ["Lagerkasse"]
    assert set(view.balances_at_protocol_date) == {str(shown.public_id)}
    # Nur, was die Blöcke zeigen: kein Live-Saldo/keine Anzahl, Buchungen nach Filter des Blocks
    assert view.accounts[0].transaction_count == 0
    assert [tx.description for tx in view.transactions[str(shown.public_id)]] == ["Beitrag"]

    draft_element = make_protocol_element(db, org["draft"].id)
    make_protocol_element_block(db, draft_element.id, {"finance_account_id": shown.id}, element_type_code="finance_balance")
    for protocol, user in ((org["draft"], org["reader"]), (org["closed"], make_current_user(org["other"].id, role="admin"))):
        with pytest.raises(HTTPException) as exc:
            finance_routes.get_protocol_finance_view(protocol.public_id, db=db, user=user)
        assert exc.value.status_code == 404


# ── 2. Meine Aufgaben ohne «Sitzungen ansehen» ───────────────────────────────────────────────

def test_my_todos_without_meetings_read_show_only_todos_without_protocol(db, org):
    element = make_protocol_element(db, org["closed"].id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    in_protocol = make_protocol_todo(db, block.id, task="Aus Protokoll")
    standalone = make_protocol_todo(db, None, task="Ohne Protokoll", tenant_id=org["tenant"].id)
    for todo in (in_protocol, standalone):
        todo.assigned_participant_id = org["me"].id
    db.flush()

    own_only = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=frozenset({"todos.complete_own", "finances.read"}))
    assert [item.task for item in todo_routes.list_my_todos(skip=0, limit=100, db=db, user=own_only)] == ["Ohne Protokoll"]
    assert {item.task for item in todo_routes.list_my_todos(skip=0, limit=100, db=db, user=org["reader"])} == {"Aus Protokoll", "Ohne Protokoll"}

    nothing = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=frozenset({"finances.read"}))
    with pytest.raises(HTTPException) as exc:
        todo_routes.list_my_todos(skip=0, limit=100, db=db, user=nothing)
    assert exc.value.status_code == 403


# ── 3. Warnung beim Zuweisen ────────────────────────────────────────────────────────────────

def _check(db, user, kind, ids, **extra):
    payload = participant_routes.AssignmentVisibilityRequest(kind=kind, participant_ids=ids, **extra)
    return {row.participant_id: row for row in participant_routes.check_assignment_visibility(payload, db=db, user=user)}


def test_assignment_visibility_for_todos(db, org):
    reader = make_participant(db, org["tenant"].id, "Rita Leserin")  # Standardrolle reader (ohne Entwürfe)
    nobody = make_participant(db, org["tenant"].id, "Nora Ohnerecht")
    assign_roles(db, nobody)
    writer_person = make_participant(db, org["tenant"].id, "Willi Schreiber")
    assign_roles(db, writer_person, "writer")
    foreign = make_participant(db, org["other"].id, "Fremde Person")
    ids = [reader.public_id, nobody.public_id, writer_person.public_id, foreign.public_id]

    writer = make_current_user(org["tenant"].id, role="writer")
    rows = _check(db, writer, "todo", ids, protocol_id=org["draft"].public_id)
    assert foreign.public_id not in rows  # fremde Person: kein Eintrag
    assert rows[writer_person.public_id].can_see is True
    assert rows[reader.public_id].can_see is False and rows[reader.public_id].visible_after_close is True
    assert rows[nobody.public_id].can_see is False and rows[nobody.public_id].visible_after_close is False
    # Ohne access.manage keine Rechte-Details
    assert all(row.missing_permission is None for row in rows.values())

    admin = make_current_user(org["tenant"].id, role="admin")
    rows = _check(db, admin, "todo", ids, protocol_id=org["draft"].public_id)
    # Entwurf, später lesbar: kein fehlendes Recht, nur der Grund «draft_later»
    assert rows[reader.public_id].reason == "draft_later" and rows[reader.public_id].missing_permission is None
    assert rows[nobody.public_id].missing_permission == "meetings.read"

    # Pendenz ohne Protokoll: «Meine Aufgaben» genügt (todos.complete_own)
    rows = _check(db, writer, "todo", ids)
    assert rows[reader.public_id].can_see is True and rows[nobody.public_id].can_see is False


def test_assignment_visibility_for_submissions_and_permissions(db, org):
    grant_tenant_feature(db, org["tenant"].id, "abgabebox")
    reader = make_participant(db, org["tenant"].id, "Rita Leserin")
    kassier = make_participant(db, org["tenant"].id, "Karl Kasse")
    assign_roles(db, kassier, "kassier")
    manager = make_current_user(org["tenant"].id, role="admin", features=None)
    rows = _check(db, manager, "submission", [reader.public_id, kassier.public_id])
    assert rows[reader.public_id].can_see is False and rows[reader.public_id].missing_permission == "submissions.read"
    assert rows[kassier.public_id].can_see is True

    # Wer zuweist, braucht das passende Recht
    with pytest.raises(HTTPException) as exc:
        _check(db, make_current_user(org["tenant"].id, permissions=frozenset({"meetings.read", "meetings.edit"})), "submission", [reader.public_id])
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        _check(db, make_current_user(org["tenant"].id, permissions=frozenset({"submissions.manage"})), "todo", [reader.public_id])
    assert exc.value.status_code == 403


def test_assignment_visibility_hides_unreadable_or_foreign_protocols(db, org):
    reader_person = make_participant(db, org["tenant"].id, "Rita Leserin")
    # Meetings.edit ohne Entwürfe gibt es nicht als Standardrolle: eigene Rechte-Kombination
    editor_without_drafts = make_current_user(org["tenant"].id, permissions=frozenset({"meetings.read", "meetings.edit"}))
    with pytest.raises(HTTPException) as exc:
        _check(db, editor_without_drafts, "todo", [reader_person.public_id], protocol_id=org["draft"].public_id)
    assert exc.value.status_code == 404
    foreign_admin = make_current_user(org["other"].id, role="admin")
    with pytest.raises(HTTPException) as exc:
        _check(db, foreign_admin, "todo", [reader_person.public_id], protocol_id=org["closed"].public_id)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        _check(db, foreign_admin, "submission", [reader_person.public_id], submission_assignment_id=uuid.uuid4())
    assert exc.value.status_code == 404


def test_build_of_closed_protocol_shows_its_finance_and_fines_blocks(db, org):
    from app.documents import service as document_service

    account = make_finance_account(db, org["tenant"].id, name="Lagerkasse")
    for protocol in (org["closed"], org["draft"]):
        element = make_protocol_element(db, protocol.id)
        make_protocol_element_block(db, element.id, {"finance_account_id": account.id}, element_type_code="finance_balance")
        make_protocol_element_block(db, element.id, {}, sort_index=1, element_type_code="fine_list")
        make_fine(db, protocol.id, account.id, participant_name_snapshot="Max Andere")
    prepared = document_service.prepare(db, org["reader"], org["tenant"].id, DocumentRequest(protocol_id=org["closed"].public_id, document_type="protocol"))
    assert prepared.full_view is True
    assert prepared.missing == []
    assert prepared.ctx.user is org["reader"]  # mandantenweite Bausteine prüfen weiter die Person

    drafts = make_current_user(org["tenant"].id, user_id=org["me"].id, permissions=READER | {"meetings.read_drafts"})
    # Entwurf (1.14): kein eingeschränktes PDF, sondern fehlende Rechte (Bearbeiten, Finanzen, Bussen aller)
    prepared = document_service.prepare(db, drafts, org["tenant"].id, DocumentRequest(protocol_id=org["draft"].public_id, document_type="protocol"), defer_missing=True)
    assert prepared.full_view is False and prepared.draft_without_edit
    assert {"finance", "fines_all"} <= {entry.tag for entry in prepared.missing}


# ── Grund-Codes der Zuweisungs-Hinweise (1.16) ──────────────────────────────────────────────

def _reasons(db, org, ids, protocol, admin=True):
    actor = make_current_user(org["tenant"].id, role="admin" if admin else "writer")
    return _check(db, actor, "todo", ids, protocol_id=protocol.public_id)


def test_assignment_reason_draft_readable_later_and_after_publication(db, org):
    reader = make_participant(db, org["tenant"].id, "Rita Leserin")
    ids = [reader.public_id]
    # Entwurf: die Person liest das veröffentlichte Protokoll -> kein Warngrund, nur «später»
    row = _reasons(db, org, ids, org["draft"])[reader.public_id]
    assert (row.can_see, row.reason, row.visible_after_close) == (False, "draft_later", True)
    # Auch ohne access.manage wird dieser Hinweis gezeigt
    assert _reasons(db, org, ids, org["draft"], admin=False)[reader.public_id].reason == "draft_later"
    # Bereits veröffentlicht: sie sieht es
    assert _reasons(db, org, ids, org["closed"])[reader.public_id].can_see is True


def test_assignment_reason_reading_circle(db, org):
    from app.models import Circle

    reader = make_participant(db, org["tenant"].id, "Rita Leserin")
    circle = Circle(tenant_id=org["tenant"].id, name="Vorstand")
    db.add(circle)
    db.flush()
    for protocol in (org["draft"], org["closed"]):
        protocol.reading_circle_id = circle.id
    db.flush()
    for protocol in (org["draft"], org["closed"]):
        row = _reasons(db, org, [reader.public_id], protocol)[reader.public_id]
        assert (row.can_see, row.reason, row.circle_name) == (False, "not_in_circle", "Vorstand")
    # Ohne Rollenverwaltung kein Grund und kein Kreisname (keine Rechte-Auskunft über andere)
    plain = _reasons(db, org, [reader.public_id], org["closed"], admin=False)[reader.public_id]
    assert (plain.reason, plain.circle_name, plain.missing_permission) == (None, None, None)


def test_assignment_reason_missing_right_and_level(db, org):
    nobody = make_participant(db, org["tenant"].id, "Nora Ohnerecht")
    assign_roles(db, nobody)
    row = _reasons(db, org, [nobody.public_id], org["draft"])[nobody.public_id]
    assert (row.can_see, row.reason, row.missing_permission, row.visible_after_close) == (False, "missing_read", "meetings.read", False)

    reader = make_participant(db, org["tenant"].id, "Rita Leserin")
    org["draft"].classification = 2
    org["closed"].classification = 2
    db.flush()
    for protocol in (org["draft"], org["closed"]):
        row = _reasons(db, org, [reader.public_id], protocol)[reader.public_id]
        assert (row.can_see, row.reason) == (False, "level")
