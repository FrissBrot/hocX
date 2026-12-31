"""Geschäftspartner (1.19 GP1): Stammsatz mit Rollen Debitor/Kreditor/Kunde/Lieferant.

Lesen ``partners.read``, Schreiben ``partners.manage``, jeweils mit Feature ``business_partners``
(``write=False`` nur für reine Lesewege). Privatdaten einer Person (Adresse, E-Mail, IBAN; bei
Mitglieds-Partnern die Kontaktdaten des Mitglieds) zusätzlich nur mit ``participants.contact_details``
und MFA-Nachweis (Entscheid E2 b); ohne werden sie leer geliefert (``private_hidden``) und können nicht
geändert werden. Das Ansehen wird ohne Werte auditiert (Lese-Audit, SECURITY-RULES 3.1).

Fremde und unbekannte IDs ergeben dieselbe 404; Rechte werden vorher geprüft (kein Orakel).
Datenauskunft je Partner: ``POST /partners/{id}/personal-data`` (``participants.export``, frische
Anmeldung), passwortgeschütztes ZIP wie die Auskunft je Person.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db, release_for_stream
from app.core.features_generated import F
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models import AppUser, Tenant
from app.models.partner_entities import BusinessPartner
from app.schemas import business_partner as sch
from app.schemas.base import MAX_QUERY_OFFSET
from app.schemas.data_export import ProtectedExportRequest
from app.services import business_partner_service as partners
from app.services import invoice_service
from app.services import partner_overview_service as partner_overview
from app.services.audit_service import AuditService

router = APIRouter()

_NOT_FOUND = "Business partner not found"
_EMPTY_PRIVATE = {"address_extra": None, "street": None, "building_number": None, "postal_code": None, "town": None,
                  "country": None, "email": None, "iban": None}


def _read_access(user: CurrentUser) -> None:
    require_permission(user, P.PARTNERS_READ)
    require_feature(user, F.BUSINESS_PARTNERS, write=False)


def _write_access(user: CurrentUser) -> None:
    require_permission(user, P.PARTNERS_MANAGE)
    require_feature(user, F.BUSINESS_PARTNERS)


def _error(exc: partners.PartnerError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail())


def _partner_or_404(db: Session, user: CurrentUser, partner_id: uuid.UUID) -> BusinessPartner:
    partner = partners.get(db, user.current_tenant_id, partner_id)
    if partner is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return partner


def _detail(db: Session, user: CurrentUser, partner: BusinessPartner) -> tuple[sch.PartnerRead, bool]:
    """Antwort und ob Privatdaten gezeigt wurden (für das Lese-Audit)."""
    roles = partners.roles_of(db, [partner.id]).get(partner.id, [])
    private = partners.is_private(partner)
    visible = not private or partners.can_see_private(user)
    member: AppUser | None = None
    values = {key: getattr(partner, key) for key in ("name", "first_name", "last_name", "address_extra", "street",
                                                    "building_number", "postal_code", "town", "country", "email",
                                                    "language", "iban")}
    if partner.member_user_id is not None:
        member = partners.member_names(db, user.current_tenant_id, {partner.member_user_id}).get(partner.member_user_id)
        contact = partners.member_contact(db, user.current_tenant_id, partner.member_user_id)
        values.update(
            first_name=member.first_name if member else None, last_name=member.last_name if member else None,
            language=member.preferred_language if member else None, email=member.email if member else None,
            address_extra=contact.address_extra if contact else None, street=contact.street if contact else None,
            postal_code=contact.zip if contact else None, town=contact.town if contact else None,
            country=contact.country if contact else None,
        )
    # Ob eine Postadresse vorhanden ist (nur Ja/Nein): auch ohne Recht sichtbar («Adresse vorhanden», E2 b)
    has_address = bool(values.get("street") and values.get("town"))
    if not visible:
        values.update(_EMPTY_PRIVATE)
    shown_private = private and visible and any(values.get(key) for key in _EMPTY_PRIVATE)
    read = sch.PartnerRead(
        id=partner.public_id, number=partner.number, kind=partner.kind,
        member_id=member.public_id if member is not None else None,
        display_name=partners.display_name(partner, member), note=partner.note, roles=roles, source=partner.source,
        status=partner.status, archived_at=partner.archived_at, anonymized_at=partner.anonymized_at,
        private_hidden=private and not visible, has_address=has_address, lock_version=partner.lock_version, created_at=partner.created_at,
        updated_at=partner.updated_at, **values,
    )
    return read, shown_private


def _respond(db: Session, user: CurrentUser, partner: BusinessPartner) -> sch.PartnerRead:
    """Antwort nach einem Schreibweg. Zeigt sie Privatdaten, gilt das als Ansehen (Lese-Audit wie GET,
    Security-Review GP1 F2) - sonst wäre ein leeres PUT ein Lesen ohne Spur."""
    db.refresh(partner)
    read, shown_private = _detail(db, user, partner)
    if shown_private:
        partners.audit_view(db, viewer=user, partner=partner)
    return read


def _commit(db: Session, message: str) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "partner_db_conflict", "message": message}) from exc


def _guard_private_write(user: CurrentUser, kind: str, values: dict) -> None:
    """Privatfelder einer Person nur mit Kontaktdaten-Recht + MFA schreiben (Schreiben strenger als Lesen)."""
    if kind == "person" and any(key in values for key in partners.PRIVATE_FIELDS):
        _require_private(user)


def _require_private(user: CurrentUser) -> None:
    try:
        partners.require_private(user)
    except partners.PartnerError as exc:
        raise _error(exc) from exc


def _sees_invoices(user: CurrentUser) -> bool:
    return user.can(P.FINANCES_READ) and user.has_feature(F.INVOICING, write=False)


@router.get("/partners", response_model=sch.PartnerListResponse)
def list_business_partners(
    q: str | None = Query(default=None, max_length=100),
    role: str | None = Query(default=None, max_length=20),
    status: str = Query(default="active", pattern="^(active|archived|all)$"),
    kind: str | None = Query(default=None, pattern="^(person|organization)$"),
    source: str | None = Query(default=None, pattern="^(manual|hitobito|invoice_history)$"),
    limit: int = Query(default=50, ge=1, le=partners.LIST_LIMIT_MAX),
    offset: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Liste ohne Privatadressen (Nummer, Name, Rollen, Status; Ort nur bei Firmen) - kein Lese-Audit nötig.
    Bei Privatpersonen nur, ob eine Adresse vorhanden ist (Entscheid E2 b, Darstellung «Adresse vorhanden»)."""
    _read_access(user)
    try:
        page = partners.list_partners(db, user.current_tenant_id, query=q, role=role, status=status, limit=limit,
                                      offset=offset, kind=kind, source=source)
    except partners.PartnerError as exc:
        raise _error(exc) from exc
    open_counts = (
        partner_overview.open_invoice_counts(db, user.current_tenant_id, [item.id for item in page.items])
        if _sees_invoices(user) else None
    )
    contacts = partners.member_contacts(
        db, user.current_tenant_id, {item.member_user_id for item in page.items if item.member_user_id is not None})
    items = []
    for item in page.items:
        member = page.members.get(item.member_user_id)
        if item.member_user_id is not None:
            contact = contacts.get(item.member_user_id)
            has_address = bool(contact and contact.street and contact.town)
        else:
            has_address = bool(item.street and item.town)
        items.append(sch.PartnerListItem(
            id=item.public_id, number=item.number, kind=item.kind,
            display_name=partners.display_name(item, member),
            is_member=item.member_user_id is not None, roles=page.roles.get(item.id, []), status=item.status,
            anonymized=item.anonymized_at is not None, source=item.source,
            town=item.town if item.kind == "organization" else None, has_address=has_address,
            member_id=member.public_id if member is not None else None,
            open_invoices=open_counts.get(item.id, 0) if open_counts is not None else None,
        ))
    counts = partners.role_counts(db, user.current_tenant_id, query=q, status=status, kind=kind, source=source)
    return sch.PartnerListResponse(total=page.total, items=items, role_counts=counts)


@router.post("/partners/similar", response_model=sch.PartnerSimilarList)
def similar_business_partners(payload: sch.PartnerSimilarQuery, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Dubletten-Hinweis beim Anlegen (Name + PLZ, nie E-Mail). Nur für Pflegende; Ort nur bei Firmen.
    POST nur, damit Name und PLZ einer Person nicht in Zugriffsprotokollen stehen - ändert nichts."""
    _read_access(user)
    require_permission(user, P.PARTNERS_MANAGE)
    enforce_rate_limit(f"partner-similar:{user.user_id}", limit=600, period_seconds=3600)
    name, postal_code, exclude = payload.name, payload.postal_code, payload.exclude
    exclude_id = None
    if exclude is not None:
        excluded = partners.get(db, user.current_tenant_id, exclude)
        exclude_id = excluded.id if excluded is not None else None
    found = partners.similar_partners(
        db, user.current_tenant_id, name=name, postal_code=postal_code, exclude_id=exclude_id,
    )
    members = partners.member_names(db, user.current_tenant_id, {p.member_user_id for p in found if p.member_user_id is not None})
    return sch.PartnerSimilarList(items=[
        sch.PartnerSimilar(id=p.public_id, number=p.number, kind=p.kind, display_name=partners.display_name(p, members.get(p.member_user_id)),
                           town=p.town if p.kind == "organization" else None, status=p.status)
        for p in found
    ])


@router.post("/partners", response_model=sch.PartnerRead, status_code=201)
def create_business_partner(payload: sch.PartnerCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    values = payload.changes()
    _guard_private_write(user, payload.kind, values)
    try:
        member_user_id = partners.resolve_member(db, user.current_tenant_id, payload.member_id) if payload.member_id else None
        partner = partners.create(db, tenant_id=user.current_tenant_id, kind=payload.kind, values=values,
                                  roles=set(payload.roles), actor=user, member_user_id=member_user_id)
    except partners.PartnerError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Partner could not be saved")
    return _respond(db, user, partner)


@router.get("/partners/{partner_id}", response_model=sch.PartnerRead)
def get_business_partner(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read_access(user)
    partner = _partner_or_404(db, user, partner_id)
    read, shown_private = _detail(db, user, partner)
    if shown_private:
        # Erst nach dem Lesen: audit_view committet (Mandantenbindung danach weg)
        partners.audit_view(db, viewer=user, partner=partner)
    return read


@router.get("/partners/{partner_id}/summary", response_model=sch.PartnerSummary)
def get_business_partner_summary(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Was am Partner hängt (Detailseite): Zähler immer; Rechnungen, Guthaben und Mahnsperre nur mit
    ``finances.read`` + Feature ``invoicing``; Lieferantenrechnungen nur mit ``finances.read`` + ``finance``.
    Keine Adressen - Rechnungen nur mit Nummer, Buch, Betrag und Status."""
    _read_access(user)
    partner = _partner_or_404(db, user, partner_id)
    refs = partners.references(db, partner)
    summary = sch.PartnerSummary(can_delete=not any(refs.values()))
    if user.can(P.PROJECTS_READ) and user.has_feature(F.PROJECTS, write=False):
        summary.projects = refs["projects"]
    if _sees_invoices(user):
        summary.invoices = refs["invoices"]
        summary.payer_links = refs["payer_links"]
        overview = partner_overview.finance_overview(db, partner)
        currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == user.current_tenant_id)) or "CHF"
        summary.finance = sch.PartnerFinance(
            invoices=[
                sch.PartnerInvoiceRow(
                    id=inv.public_id, number=inv.number, status=inv.status, book_id=book.public_id if book else None,
                    book_name=book.name if book else None, currency=inv.currency, total_rappen=int(inv.total_rappen),
                    open_rappen=invoice_service.open_from_columns(inv), issue_date=inv.issue_date, due_date=inv.due_date,
                )
                for inv, book in overview.invoices
            ],
            invoice_total=overview.invoice_total, open_count=overview.open_count, open_rappen=overview.open_rappen,
            currency=currency,
            credits=[
                sch.PartnerCreditRow(id=c.public_id, status=c.status, amount_rappen=int(c.amount_rappen),
                                     book_id=book.public_id if book else None, book_name=book.name if book else None,
                                     created_at=c.created_at)
                for c, book in overview.credits
            ],
            credit_rappen=sum(int(c.amount_rappen) for c, _ in overview.credits),
            reminder_block_reason=partner.reminder_block_reason, reminder_block_until=partner.reminder_block_until,
        )
    if user.can(P.FINANCES_READ) and user.has_feature(F.FINANCE, write=False):
        open_count, total = partner_overview.supplier_invoice_counts(db, partner)
        summary.supplier_invoices = refs["supplier_invoices"]
        summary.suppliers = sch.PartnerSuppliers(open_count=open_count, total=total)
    return summary


@router.put("/partners/{partner_id}", response_model=sch.PartnerRead)
def update_business_partner(
    partner_id: uuid.UUID, payload: sch.PartnerUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _write_access(user)
    partner = _partner_or_404(db, user, partner_id)
    values = payload.changes()
    _guard_private_write(user, payload.kind or partner.kind, values)
    # Art wechseln (Person ↔ Organisation) betrifft die Einordnung der Adresse: nur mit Kontaktdaten-Recht
    if payload.kind and payload.kind != partner.kind:
        _require_private(user)
    try:
        partners.update(db, partner, values=values, kind=payload.kind, lock_version=payload.lock_version, actor=user)
    except partners.PartnerError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Partner could not be saved")
    return _respond(db, user, partner)


@router.put("/partners/{partner_id}/roles", response_model=sch.PartnerRead)
def set_business_partner_roles(
    partner_id: uuid.UUID, payload: sch.PartnerRolesUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _write_access(user)
    partner = _partner_or_404(db, user, partner_id)
    try:
        partners.set_roles(db, partner, set(payload.roles), actor=user, can_see_private=partners.can_see_private(user))
    except partners.PartnerError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Roles could not be saved")
    return _respond(db, user, partner)


@router.post("/partners/{partner_id}/archive", response_model=sch.PartnerRead)
def archive_business_partner(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    partner = _partner_or_404(db, user, partner_id)
    try:
        partners.archive(db, partner, actor=user)
    except partners.PartnerError as exc:
        # Bestätigte Zahler-Zuordnung (GP4): erst beenden; geprüft vor jedem Schreiben
        raise _error(exc) from exc
    _commit(db, "Partner could not be archived")
    return _respond(db, user, partner)


@router.post("/partners/{partner_id}/restore", response_model=sch.PartnerRead)
def restore_business_partner(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    partner = _partner_or_404(db, user, partner_id)
    try:
        partners.restore(db, partner, actor=user)
    except partners.PartnerError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Partner could not be restored")
    return _respond(db, user, partner)


@router.post("/partners/{partner_id}/anonymize", response_model=sch.PartnerRead)
def anonymize_business_partner(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Personendaten unwiderruflich leeren (Löschbegehren bei Aufbewahrungspflicht). Frische Anmeldung."""
    _write_access(user)
    partner = _partner_or_404(db, user, partner_id)
    # Privatdaten einer Person löschen ist Schreiben auf Kontaktdaten (Schreiben strenger als Lesen)
    if partners.is_private(partner):
        _require_private(user)
    require_recent_auth(user, kind=ADMIN, action="business_partner.anonymize")
    partners.anonymize(db, partner, actor=user)
    _commit(db, "Partner could not be anonymized")
    return _respond(db, user, partner)


@router.delete("/partners/{partner_id}", status_code=204)
def delete_business_partner(partner_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    partner = _partner_or_404(db, user, partner_id)
    try:
        partners.delete_partner(db, partner, actor=user)
    except partners.PartnerError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Partner could not be deleted")
    return Response(status_code=204)


@router.post("/partners/{partner_id}/personal-data")
def export_business_partner_data(
    partner_id: uuid.UUID, payload: ProtectedExportRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Datenauskunft je Partner als passwortgeschütztes ZIP (DSG Art. 25, DSGVO Art. 15)."""
    _read_access(user)
    require_permission(user, P.PARTICIPANTS_EXPORT)
    require_recent_auth(user, kind=ADMIN, action="business_partner.export")
    enforce_rate_limit(f"partner-data-export:{user.user_id}", limit=30, period_seconds=3600)
    partner = _partner_or_404(db, user, partner_id)
    if partner.member_user_id is not None:
        # Die Daten stehen in der Auskunft des Mitglieds (POST /participants/{id}/personal-data)
        raise HTTPException(status_code=409, detail={"code": "partner_member_use_person_export", "message": "Auskunft über die Person"})
    if partners.is_private(partner):
        _require_private(user)
    from app.services.data_export import partner as partner_export

    try:
        archive, filename, data = partner_export.build_archive(db, partner, password=payload.password, language=user.preferred_language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    path = archive.path
    try:
        AuditService().log(db, action="business_partner.data_exported", actor=user, entity_type=partners.ENTITY,
                           entity_id=partner.id, details={"links": len(data["partner_links"]), "encrypted": True})
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return release_for_stream(
        db, FileResponse(path, filename=filename, media_type="application/zip", background=BackgroundTask(lambda: path.unlink(missing_ok=True))),
    )

