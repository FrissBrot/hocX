"""Kundenakte (1.19 P5) und «Aus bisherigen Rechnungen übernehmen» (GP7, Entscheid E6 b).

Ansprechpersonen und Notizen: lesen ``partners.read``, schreiben ``partners.manage`` (Feature
``business_partners``). Ansprechpersonen sind geschäftliche Kontakte von Firmen (kein Kontaktdaten-Recht
nötig). Notizen gehen nie an Assistent oder Connector.

Vorschläge aus Rechnungen: Liste mit ``partners.manage`` + ``finances.read`` (Feature ``invoicing``); die
eingetippten Adressen sind geschützte Kontaktadressen (GP-02) und erscheinen nur mit
``participants.contact_details`` + MFA (Lese-Audit ohne Werte). Übernehmen verlangt dasselbe Recht, weil der
neue Partner die Adresse trägt. Fremde IDs ergeben 404.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db, release_for_stream
from app.core.features_generated import F
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models import AppUser
from app.models.partner_entities import BusinessPartner, PartnerNote
from app.schemas import partner_crm as sch
from app.schemas.data_export import ProtectedExportRequest
from app.services import business_partner_service as partners
from app.services import partner_crm_service as crm
from app.services import invoice_service, public_id_service
from app.services.audit_service import AuditService

router = APIRouter()


def _read(user: CurrentUser) -> None:
    require_permission(user, P.PARTNERS_READ)
    require_feature(user, F.BUSINESS_PARTNERS, write=False)


def _write(user: CurrentUser) -> None:
    require_permission(user, P.PARTNERS_MANAGE)
    require_feature(user, F.BUSINESS_PARTNERS)


def _partner(db: Session, user: CurrentUser, partner_id: uuid.UUID) -> BusinessPartner:
    partner = partners.get(db, user.current_tenant_id, partner_id)
    if partner is None:
        raise HTTPException(status_code=404, detail="Business partner not found")
    return partner


def _error(exc: crm.CrmError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail())


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "partner_db_conflict", "message": "Nicht gespeichert"}) from exc


def _contact_read(contact) -> sch.ContactRead:
    return sch.ContactRead(
        id=contact.public_id, first_name=contact.first_name, last_name=contact.last_name, function=contact.function,
        email=contact.email, phone=contact.phone, is_primary=contact.is_primary, note=contact.note,
        archived_at=contact.archived_at, anonymized_at=contact.anonymized_at, lock_version=contact.lock_version,
        created_at=contact.created_at, updated_at=contact.updated_at,
    )


# ── Vorschläge aus bisherigen Rechnungen (vor /partners/{id}, sonst fängt dessen Pfad) ──────────────


def _suggestion_access(user: CurrentUser) -> None:
    _write(user)
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)


@router.get("/partners/invoice-suggestions", response_model=sch.SuggestionList)
def list_invoice_suggestions(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _suggestion_access(user)
    tenant_id = user.current_tenant_id
    groups = crm.suggestions(db, tenant_id)
    visible = partners.can_see_private(user)
    members = partners.member_names(db, tenant_id, {g.similar.member_user_id for g in groups if g.similar and g.similar.member_user_id})
    items = []
    for group in groups:
        snap = group.snapshot
        items.append(sch.Suggestion(
            key=group.key, name=group.name, variants=group.variants if len(group.variants) > 1 else [],
            count=group.count, last_issue_date=group.last_issue_date,
            has_address=bool(snap.get("street") and snap.get("town")), address_hidden=not visible,
            street=" ".join(p for p in (snap.get("street"), snap.get("building_number")) if p) or None if visible else None,
            postal_code=(snap.get("postal_code") or None) if visible else None,
            town=(snap.get("town") or None) if visible else None,
            similar_id=group.similar.public_id if group.similar else None,
            similar_name=partners.display_name(group.similar, members.get(group.similar.member_user_id)) if group.similar else None,
        ))
    if visible and any(item.has_address for item in items):
        # Eingetippte Adressen sind geschützte Kontaktadressen: Ansehen ohne Werte protokollieren, gedrosselt
        # je Betrachter wie invoice_service.audit_address_view (SECURITY-RULES 3.1)
        recent = db.scalar(text(
            "SELECT 1 FROM audit_log WHERE actor_user_id = :viewer AND tenant_id = :tenant_id AND action = :action"
            " AND entity_type = 'invoice_suggestions' AND created_at > now() - make_interval(mins => :minutes) LIMIT 1"
        ), {"viewer": user.user_id, "tenant_id": tenant_id, "action": invoice_service.ADDRESS_VIEW_AUDIT_ACTION,
            "minutes": invoice_service.ADDRESS_VIEW_AUDIT_MINUTES})
        if recent is None:
            AuditService().log(db, action=invoice_service.ADDRESS_VIEW_AUDIT_ACTION, actor=user, entity_type="invoice_suggestions",
                               entity_id=None, details={"suggestions": len(items)}, commit=False)
            db.commit()
    return sch.SuggestionList(items=items, can_adopt=visible)


@router.post("/partners/invoice-suggestions/adopt", response_model=sch.AdoptResult)
def adopt_invoice_suggestions(payload: sch.AdoptRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _suggestion_access(user)
    try:
        partners.require_private(user)
    except partners.PartnerError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    try:
        created = crm.adopt(db, user.current_tenant_id, [(item.key, item.kind) for item in payload.items], actor=user)
    except crm.CrmError as exc:
        db.rollback()  # teilweise angelegte Partner verwerfen
        raise _error(exc) from exc
    _commit(db)
    return sch.AdoptResult(created=len(created), ids=[p.public_id for p in created])


@router.post("/partners/invoice-suggestions/dismiss", response_model=sch.DismissResult)
def dismiss_invoice_suggestions(payload: sch.DismissRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _suggestion_access(user)
    added = crm.dismiss(db, user.current_tenant_id, payload.keys, actor=user)
    _commit(db)
    return sch.DismissResult(dismissed=added)


# ── Ansprechpersonen ─────────────────────────────────────────────────────


@router.get("/partners/{partner_id}/contacts", response_model=list[sch.ContactRead])
def list_contacts(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read(user)
    partner = _partner(db, user, partner_id)
    return [_contact_read(c) for c in crm.contacts_of(db, partner)]


@router.post("/partners/{partner_id}/contacts", response_model=sch.ContactRead, status_code=201)
def create_contact(partner_id: uuid.UUID, payload: sch.ContactWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write(user)
    partner = _partner(db, user, partner_id)
    try:
        contact = crm.create_contact(db, partner, payload.changes(), actor=user)
    except crm.CrmError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db)
    db.refresh(contact)
    return _contact_read(contact)


def _contact(db: Session, partner: BusinessPartner, contact_id: uuid.UUID):
    contact = crm.get_contact(db, partner, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return contact


@router.put("/partners/{partner_id}/contacts/{contact_id}", response_model=sch.ContactRead)
def update_contact(partner_id: uuid.UUID, contact_id: uuid.UUID, payload: sch.ContactUpdate,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write(user)
    partner = _partner(db, user, partner_id)
    contact = _contact(db, partner, contact_id)
    try:
        crm.update_contact(db, partner, contact, payload.changes(), lock_version=payload.lock_version, actor=user)
    except crm.CrmError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db)
    db.refresh(contact)
    return _contact_read(contact)


@router.post("/partners/{partner_id}/contacts/{contact_id}/archive", response_model=sch.ContactRead)
def archive_contact(partner_id: uuid.UUID, contact_id: uuid.UUID, payload: sch.ContactArchive,
                    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write(user)
    partner = _partner(db, user, partner_id)
    contact = _contact(db, partner, contact_id)
    try:
        crm.archive_contact(db, partner, contact, archived=payload.archived, actor=user)
    except crm.CrmError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db)
    db.refresh(contact)
    return _contact_read(contact)


@router.post("/partners/{partner_id}/contacts/{contact_id}/anonymize", response_model=sch.ContactRead)
def anonymize_contact(partner_id: uuid.UUID, contact_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Löschbegehren der Ansprechperson: Personendaten unwiderruflich leeren (frische Anmeldung)."""
    _write(user)
    partner = _partner(db, user, partner_id)
    contact = _contact(db, partner, contact_id)
    require_recent_auth(user, kind=ADMIN, action="partner_contact.anonymize")
    crm.anonymize_contact(db, contact, actor=user)
    _commit(db)
    db.refresh(contact)
    return _contact_read(contact)


@router.post("/partners/{partner_id}/contacts/{contact_id}/personal-data")
def export_contact_data(
    partner_id: uuid.UUID, contact_id: uuid.UUID, payload: ProtectedExportRequest, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datenauskunft für eine Ansprechperson (DSG Art. 25, DSGVO Art. 15) als passwortgeschütztes ZIP:
    nur ihr Datensatz und Name/Nummer der Firma (gleiche Rechte wie die Auskunft je Partner)."""
    _read(user)
    require_permission(user, P.PARTICIPANTS_EXPORT)
    require_recent_auth(user, kind=ADMIN, action="partner_contact.export")
    enforce_rate_limit(f"partner-data-export:{user.user_id}", limit=30, period_seconds=3600)
    partner = _partner(db, user, partner_id)
    if partner.kind != "organization":
        # Ansprechpersonen gibt es nur an Firmen; wurde die Art später geändert, gilt die Auskunft über den
        # Partner (mit Privat-Prüfung) - Security-Review P5
        raise HTTPException(status_code=409, detail=crm.CrmError("contacts_only_organization", status=409).detail())
    contact = _contact(db, partner, contact_id)
    from app.services.data_export import partner as partner_export

    try:
        archive, filename, _data = partner_export.build_contact_archive(
            db, partner, contact, password=payload.password, language=user.preferred_language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    path = archive.path
    try:
        AuditService().log(db, action="partner_contact.data_exported", actor=user, entity_type="partner_contact",
                           entity_id=contact.id, details={"partner_id": partner.id, "encrypted": True})
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return release_for_stream(
        db, FileResponse(path, filename=filename, media_type="application/zip", background=BackgroundTask(lambda: path.unlink(missing_ok=True))),
    )


# ── Notizen (Verlauf) ────────────────────────────────────────────────────


@router.get("/partners/{partner_id}/notes", response_model=list[sch.NoteRead])
def list_notes(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read(user)
    partner = _partner(db, user, partner_id)
    notes = crm.notes_of(db, partner)
    authors = {u.id: u for u in db.scalars(select(AppUser).where(
        AppUser.tenant_id == user.current_tenant_id, AppUser.id.in_({n.created_by for n in notes if n.created_by})))} if notes else {}
    return [
        sch.NoteRead(id=n.public_id, body=n.body, created_at=n.created_at,
                     author=(authors[n.created_by].display_name if n.created_by in authors else None),
                     own=n.created_by == user.user_id)
        for n in notes
    ]


@router.post("/partners/{partner_id}/notes", response_model=sch.NoteRead, status_code=201)
def add_note(partner_id: uuid.UUID, payload: sch.NoteWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write(user)
    partner = _partner(db, user, partner_id)
    try:
        note = crm.add_note(db, partner, payload.body, actor=user)
    except crm.CrmError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db)
    db.refresh(note)
    author = db.scalar(select(AppUser).where(AppUser.tenant_id == user.current_tenant_id, AppUser.id == user.user_id))
    return sch.NoteRead(id=note.public_id, body=note.body, created_at=note.created_at,
                        author=author.display_name if author else None, own=True)


@router.delete("/partners/{partner_id}/notes/{note_id}", status_code=204)
def delete_note(partner_id: uuid.UUID, note_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write(user)
    partner = _partner(db, user, partner_id)
    note = public_id_service.get_by_public_id(db, PartnerNote, note_id, tenant_id=user.current_tenant_id)
    if note is None or note.partner_id != partner.id or note.created_by != user.user_id:
        # Nur eigene Notizen; fremde und unbekannte gleich (kein Orakel)
        raise HTTPException(status_code=404, detail="Note not found")
    crm.delete_note(db, note, actor=user)
    _commit(db)
    return Response(status_code=204)
