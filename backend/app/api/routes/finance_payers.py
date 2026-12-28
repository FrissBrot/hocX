"""Zahler-Zuordnung (1.19 GP4): wer zahlt für ein Mitglied (z. B. Eltern für ihr Kind).

Lesen: ``finances.read`` + ``partners.read`` (Features ``invoicing`` und ``business_partners``). Festlegen,
Bestätigen, Ablehnen, Beenden: ``finances.manage`` + ``partners.read`` (Entscheid 19.12.: die Kasse bestätigt
jede Umleitung). Der Rückfall «Eltern von <Kind>» legt einen privaten Partner mit der Adresse des Kindes an
und verlangt zusätzlich ``partners.manage`` sowie ``participants.contact_details`` mit zweitem Faktor
(Schreiben auf Kontaktdaten, Entscheid E2 b).

Antworten enthalten nur Namen und Partnernummer, nie Adressen. Fremde und unbekannte IDs ergeben dieselbe
404; Rechte werden vorher geprüft. Audit nur mit IDs (``partner_payer.*``, im Dienst).
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models import AppUser
from app.models.partner_entities import BusinessPartner, PartnerPayerLink
from app.schemas import business_partner as sch
from app.services import business_partner_service as partners
from app.services import partner_payer_service as payers
from app.services import public_id_service

router = APIRouter()

_NOT_FOUND = "Payer assignment not found"


def _read_access(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_READ)
    require_permission(user, P.PARTNERS_READ)
    require_feature(user, F.INVOICING, write=False)
    require_feature(user, F.BUSINESS_PARTNERS, write=False)


def _write_access(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_MANAGE)
    require_permission(user, P.PARTNERS_READ)
    require_feature(user, F.INVOICING)
    require_feature(user, F.BUSINESS_PARTNERS)


def _fallback_access(user: CurrentUser) -> None:
    # Neuer privater Partner mit Adresse: Schreiben auf Kontaktdaten (wie Partner anlegen mit Adresse)
    require_permission(user, P.PARTNERS_MANAGE)
    require_permission(user, P.PARTICIPANTS_CONTACT_DETAILS)
    if not user.mfa_verified:
        raise HTTPException(status_code=403, detail={"code": "contact_details_mfa_required", "message": "Kontaktdaten nur mit zweitem Faktor"})


def _member_or_404(db: Session, user: CurrentUser, member_id: uuid.UUID) -> AppUser:
    member = public_id_service.get_by_public_id(db, AppUser, member_id, tenant_id=user.current_tenant_id)
    if member is None:
        raise HTTPException(status_code=404, detail="Member not found")
    return member


def _partner_or_404(db: Session, user: CurrentUser, partner_id: uuid.UUID) -> BusinessPartner:
    partner = partners.get(db, user.current_tenant_id, partner_id)
    if partner is None:
        raise HTTPException(status_code=404, detail="Business partner not found")
    return partner


def _link_or_404(db: Session, user: CurrentUser, link_id: uuid.UUID) -> PartnerPayerLink:
    link = payers.get(db, user.current_tenant_id, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return link


def _reads(db: Session, tenant_id: int, links: list[PartnerPayerLink]) -> list[sch.PayerLinkRead]:
    partner_rows = {
        p.id: p for p in db.scalars(select(BusinessPartner).where(
            BusinessPartner.tenant_id == tenant_id, BusinessPartner.id.in_({link.partner_id for link in links}),
        ))
    } if links else {}
    user_ids = {link.member_user_id for link in links if link.member_user_id is not None}
    user_ids |= {p.member_user_id for p in partner_rows.values() if p.member_user_id is not None}
    users = partners.member_names(db, tenant_id, user_ids)
    out = []
    for link in links:
        partner = partner_rows[link.partner_id]
        member = users.get(link.member_user_id) if link.member_user_id is not None else None
        out.append(sch.PayerLinkRead(
            id=link.public_id, member_id=member.public_id if member else None,
            member_name=(member.display_name if member else "") or "",
            partner_id=partner.public_id, partner_number=partner.number,
            partner_name=partners.display_name(partner, users.get(partner.member_user_id)),
            status=link.status, source=link.source, valid_from=link.valid_from, valid_to=link.valid_to,
            confirmed_at=link.confirmed_at, lock_version=link.lock_version,
        ))
    return out


def _error(exc: payers.PayerError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail())


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        # z. B. gleichzeitig zweiter bestätigter Zahler (Teil-Unique) oder Partner inzwischen archiviert (Trigger)
        raise HTTPException(status_code=409, detail={"code": "payer_db_conflict", "message": "Zuordnung nicht gespeichert"}) from exc


@router.get("/finance/payers", response_model=sch.PayerLinkList)
def list_payer_links(
    member_id: Annotated[uuid.UUID | None, Query()] = None,
    partner_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[str | None, Query(pattern="^(suggested|confirmed|open)$")] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Zuordnungen eines Mitglieds (wer zahlt für es) oder eines Partners (für wen zahlt er). Ohne beides:
    Sammelansicht «Zahler» (1.19 GP2-UI) aller vorgeschlagenen und/oder bestätigten Zuordnungen
    (``status``: suggested, confirmed, open = beide; Standard open), höchstens ``SUMMARY_LIMIT``."""
    _read_access(user)
    if member_id is not None and partner_id is not None:
        raise HTTPException(status_code=422, detail={"code": "payer_filter_required", "message": "Mitglied oder Partner angeben"})
    tenant_id = user.current_tenant_id
    if member_id is None and partner_id is None:
        statuses = ("suggested", "confirmed") if status in (None, "open") else (status,)
        return sch.PayerLinkList(items=_reads(db, tenant_id, payers.links_by_status(db, tenant_id, statuses)))
    if member_id is not None:
        links = payers.links_for_member(db, tenant_id, _member_or_404(db, user, member_id).id)
    else:
        links = payers.links_for_partner(db, tenant_id, _partner_or_404(db, user, partner_id).id)
    return sch.PayerLinkList(items=_reads(db, tenant_id, links))


@router.post("/finance/payers", response_model=sch.PayerLinkRead, status_code=201)
def assign_payer(payload: sch.PayerAssign, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zahler festlegen (bestätigt). ``parent_fallback`` legt «Eltern von <Kind>» an der Kindsadresse an."""
    _write_access(user)
    if (payload.partner_id is None) == (not payload.parent_fallback):
        raise HTTPException(status_code=422, detail={"code": "payer_target_required", "message": "Partner oder Rückfall angeben"})
    if payload.parent_fallback:
        _fallback_access(user)
    tenant_id = user.current_tenant_id
    member = _member_or_404(db, user, payload.member_id)
    partner = _partner_or_404(db, user, payload.partner_id) if payload.partner_id is not None else None
    try:
        if partner is None:
            partner = payers.create_parent_fallback(db, tenant_id=tenant_id, member_user_id=member.id, actor=user)
        link = payers.assign(db, tenant_id=tenant_id, member_user_id=member.id, partner=partner, actor=user,
                             valid_from=payload.valid_from, replace=payload.replace,
                             reason="parent_fallback" if payload.parent_fallback else "manual")
    except payers.PayerError as exc:
        db.rollback()
        raise _error(exc) from exc
    except partners.PartnerError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    _commit(db)
    db.refresh(link)
    return _reads(db, tenant_id, [link])[0]


def _decide(db: Session, user: CurrentUser, link_id: uuid.UUID, payload: sch.PayerDecision, action: str) -> sch.PayerLinkRead:
    _write_access(user)
    link = _link_or_404(db, user, link_id)
    try:
        if action == "confirm":
            payers.confirm(db, link, actor=user, replace=payload.replace, lock_version=payload.lock_version)
        elif action == "reject":
            payers.reject(db, link, actor=user, lock_version=payload.lock_version)
        else:
            payers.end(db, link, actor=user, lock_version=payload.lock_version)
    except payers.PayerError as exc:
        db.rollback()
        raise _error(exc) from exc
    _commit(db)
    db.refresh(link)
    return _reads(db, user.current_tenant_id, [link])[0]


@router.post("/finance/payers/{link_id}/confirm", response_model=sch.PayerLinkRead)
def confirm_payer(link_id: uuid.UUID, payload: sch.PayerDecision, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    """Vorschlag bestätigen (wirksam ab dem nächsten Beitragslauf)."""
    return _decide(db, user, link_id, payload, "confirm")


@router.post("/finance/payers/{link_id}/reject", response_model=sch.PayerLinkRead)
def reject_payer(link_id: uuid.UUID, payload: sch.PayerDecision, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)):
    """Vorschlag ablehnen (dieselbe Paarung wird nicht wieder vorgeschlagen)."""
    return _decide(db, user, link_id, payload, "reject")


@router.post("/finance/payers/{link_id}/end", response_model=sch.PayerLinkRead)
def end_payer(link_id: uuid.UUID, payload: sch.PayerDecision, db: Session = Depends(get_db),
              user: CurrentUser = Depends(get_current_user)):
    """Zuordnung beenden: ab heute zahlt das Mitglied wieder selbst."""
    return _decide(db, user, link_id, payload, "end")
