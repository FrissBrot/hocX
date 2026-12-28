"""Verrechnung und Nachkalkulation (1.19 P8): Positionen von Hand, offene Leistungen, Vorschau, Entwurf, Leistungen einer
Rechnung (Editor), Zeile entfernen, Beilage «Stundennachweis».

Rechte: ``billing.manage`` (Positionen, Leistungen wählen, Entwurf erzeugen, Zeile entfernen) mit Feature
``project_billing`` (verlangt ``projects`` und ``invoicing``); Lesen der Nachkalkulation und der Positionen mit
``billing.manage`` oder ``finances.read``. Die Leistungen einer Rechnung und die Beilage lesen ``finances.read``.
Ausstellen bleibt ``finances.manage`` (Rechnungs-Routen). Das Projekt muss für die Person sichtbar sein
(``project_service``); fremde, unbekannte und nicht sichtbare IDs ergeben dieselbe 404. Entwurf an den Kunden des
Projekts (Geschäftspartner) wie GP3: zusätzlich ``partners.read`` und Feature ``business_partners``.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_feature, require_permission
from app.models.entities import Invoice
from app.models.project_entities import Project
from app.schemas import project_billing as sch
from app.services import invoice_service, project_billing_math as bm
from app.services import project_billing_service as svc
from app.services import project_service, public_id_service, time_math, time_service
from app.services.audit_service import AuditService

router = APIRouter()
_NOT_FOUND = "Project not found"


def _error(exc: svc.BillingError) -> HTTPException:
    detail = {"code": f"billing_{exc.code}", "message": "Verrechnung nicht möglich"}
    if exc.detail:
        detail["params"] = exc.detail
    return HTTPException(status_code=exc.status, detail=detail)


def _db_error(exc: SQLAlchemyError) -> HTTPException:
    text = str(getattr(exc, "orig", exc))
    if "uq_billing_item_time_active" in text or "uq_billing_item_charge_active" in text:
        return HTTPException(status_code=409, detail={"code": "billing_selection_taken", "message": "Schon verrechnet"})
    if "HX001" in text or "fiscal_year_closed" in text or "time_period_locked" in text:
        return HTTPException(status_code=409, detail={"code": "billing_locked", "message": "Gesperrt"})
    if "HX006" in text:
        return HTTPException(status_code=409, detail={"code": "billing_immutable", "message": "Unveränderlich"})
    if "HX016" in text:
        return HTTPException(status_code=409, detail={"code": "billing_inconsistent", "message": "Verrechnung widersprüchlich"})
    return HTTPException(status_code=409, detail={"code": "billing_conflict", "message": "Konflikt"})


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc


def _atomic(db: Session, action):
    """Dienstaufruf im Savepoint: ein Fachfehler lässt nichts halb geändert zurück (ohne die ganze Sitzung zurückzurollen)."""
    savepoint = db.begin_nested()
    try:
        result = action()
    except svc.BillingError as exc:
        savepoint.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        savepoint.rollback()
        raise _db_error(exc) from exc
    savepoint.commit()
    return result


def _read_access(user: CurrentUser) -> None:
    require_any_permission(user, P.BILLING_MANAGE, P.FINANCES_READ)
    require_feature(user, F.PROJECT_BILLING, write=False)


def _manage_access(user: CurrentUser) -> None:
    require_permission(user, P.BILLING_MANAGE)
    require_feature(user, F.PROJECT_BILLING)
    require_feature(user, F.INVOICING)


def _partner_access(user: CurrentUser) -> None:
    # Rechnung an den Kunden des Projekts = Weg «Rechnung an Geschäftspartner» (GP3)
    require_permission(user, P.PARTNERS_READ)
    require_feature(user, F.BUSINESS_PARTNERS)


def _project(db: Session, user: CurrentUser, project_id: uuid.UUID, *, write: bool = False) -> Project:
    if not user.has_feature(F.PROJECTS, write=write):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    project = project_service.get_visible(db, user, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return project


def _pub(db: Session, model, internal_id: int | None) -> uuid.UUID | None:
    return public_id_service.resolve_public_id(db, model, internal_id) if internal_id is not None else None


def _charge_read(db: Session, row, state: svc.SourceState | None = None) -> sch.ChargeRead:
    state = state or svc.SourceState(state="open")
    return sch.ChargeRead(
        id=row.public_id, kind=row.kind, charge_date=row.charge_date, description=row.description,
        quantity_hundredths=int(row.quantity_hundredths), unit=row.unit, unit_rappen=int(row.unit_rappen),
        amount_rappen=int(row.amount_rappen), vat_code=row.vat_code, billable=row.billable, state=state.state,
        invoice_id=state.invoice_public_id, invoice_number=state.invoice_number, lock_version=row.lock_version,
    )


def _charges(db: Session, project: Project) -> list[sch.ChargeRead]:
    rows = svc.list_charges(db, project)
    states = svc.source_states(db, project.tenant_id, charge_ids={r.id for r in rows if r.billed_at is not None})
    return [_charge_read(db, row, states.get(("charge", row.id))) for row in rows]


# ── Positionen von Hand ──────────────────────────────────────────────────


@router.get("/projects/{project_id}/charges", response_model=list[sch.ChargeRead])
def list_charges(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read_access(user)
    project = _project(db, user, project_id)
    return _charges(db, project)


@router.post("/projects/{project_id}/charges", response_model=sch.ChargeRead, status_code=201)
def create_charge(project_id: uuid.UUID, payload: sch.ChargeWrite, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    project = _project(db, user, project_id, write=True)
    row = _atomic(db, lambda: svc.create_charge(db, user, project, payload.model_dump()))
    _commit(db)
    db.refresh(row)
    return _charge_read(db, row)


def _charge_or_404(db: Session, project: Project, charge_id: uuid.UUID):
    row = svc.get_charge(db, project, charge_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Charge not found")
    return row


@router.put("/projects/{project_id}/charges/{charge_id}", response_model=sch.ChargeRead)
def update_charge(project_id: uuid.UUID, charge_id: uuid.UUID, payload: sch.ChargeUpdate, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    project = _project(db, user, project_id, write=True)
    row = _charge_or_404(db, project, charge_id)
    values = payload.model_dump()
    lock_version = values.pop("lock_version", None)
    row = _atomic(db, lambda: svc.update_charge(db, user, project, row, values, lock_version=lock_version))
    _commit(db)
    db.refresh(row)
    return _charge_read(db, row)


@router.delete("/projects/{project_id}/charges/{charge_id}", status_code=204)
def delete_charge(project_id: uuid.UUID, charge_id: uuid.UUID, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    project = _project(db, user, project_id, write=True)
    row = _charge_or_404(db, project, charge_id)
    _atomic(db, lambda: svc.delete_charge(db, user, project, row))
    _commit(db)
    return Response(status_code=204)


# ── Offene Leistungen, Vorschau, Entwurf ─────────────────────────────────


@router.get("/projects/{project_id}/billing/candidates", response_model=sch.CandidatesRead)
def billing_candidates(project_id: uuid.UUID, until: Annotated[date | None, Query()] = None, db: Session = Depends(get_db),
                       user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    project = _project(db, user, project_id)
    found = svc.candidates(db, user, project, until)
    activity_pub = {aid: row.public_id for aid, row in found.activities.items()}
    entries: list[sch.CandidateEntryRead] = []
    groups: dict[tuple[int, int], sch.CandidateGroupRead] = {}
    order = {aid: index for index, aid in enumerate(svc._activity_order(found.activities))}
    blocked: dict[str, sch.BlockedCountRead] = {}
    for candidate in found.entries:
        entry = candidate.entry
        state = found.states.get(("time", entry.id))
        own = entry.person_user_id == user.user_id or entry.entered_by == user.user_id
        # Fremde, noch nicht freigegebene oder zurückgewiesene Einträge nur zählen, nicht einzeln (Security-Review P8 N3)
        listed = found.details or own or candidate.reason not in ("waiting", "rejected")
        if listed:
            entries.append(sch.CandidateEntryRead(
                id=entry.public_id, work_date=entry.work_date, activity_id=activity_pub[entry.activity_type_id],
                minutes=int(entry.minutes), rounded_minutes=int(entry.rounded_minutes), rounding_unit=int(entry.rounding_unit),
                person_name=entry.person_name if found.details or entry.person_user_id == user.user_id else None,
                description=entry.description if found.details or entry.person_user_id == user.user_id else None,
                selectable=candidate.selectable, reason=candidate.reason,
                invoice_id=state.invoice_public_id if state is not None else None,
            ))
        if candidate.selectable:
            key = (entry.activity_type_id, int(entry.rate_rappen))
            group = groups.get(key)
            if group is None:
                group = groups[key] = sch.CandidateGroupRead(
                    activity_id=activity_pub[entry.activity_type_id], activity_name=found.activities[entry.activity_type_id].name,
                    rate_rappen=int(entry.rate_rappen), minutes=0, rounded_minutes=0, amount_rappen=0, entry_ids=[])
            group.minutes += int(entry.minutes)
            group.rounded_minutes += int(entry.rounded_minutes)
            group.entry_ids.append(entry.public_id)
        elif candidate.reason in ("waiting", "zero", "not_billable", "draft"):
            count = blocked.setdefault(candidate.reason, sch.BlockedCountRead(reason=candidate.reason, entries=0, minutes=0))
            count.entries += 1
            count.minutes += int(entry.minutes)
    for group in groups.values():
        group.amount_rappen = time_math.amount_rappen(group.rounded_minutes, group.rate_rappen)
    charges = [_charge_read(db, row, state) for row, state in found.charges]
    return sch.CandidatesRead(
        project_id=project.public_id, until=until, details_visible=found.details,
        groups=[groups[key] for key in sorted(groups, key=lambda k: (order.get(k[0], 0), k[1]))],
        entries=entries, blocked=list(blocked.values()), charges=charges, has_partner=project.partner_id is not None,
    )


def _request(payload: sch.BillingRequestWrite) -> svc.BillingRequest:
    return svc.BillingRequest(
        entry_ids=list(payload.entry_ids), charge_ids=list(payload.charge_ids), book_public_id=payload.book_id,
        income_account_id=payload.income_account_id, vat_code=payload.vat_code, message=payload.message or None,
        draft_issue_date=payload.draft_issue_date, service_date=payload.service_date, timesheet_mode=payload.timesheet_mode,
    )


@router.post("/projects/{project_id}/billing/preview", response_model=sch.PreviewRead)
def billing_preview(project_id: uuid.UUID, payload: sch.BillingRequestWrite, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)):
    """Vorschau (rechnet den Entwurf im Savepoint und verwirft ihn; ändert nichts)."""
    _manage_access(user)
    _partner_access(user)
    project = _project(db, user, project_id, write=True)
    try:
        result = svc.preview(db, user, project, _request(payload))
    except svc.BillingError as exc:
        raise _error(exc) from exc
    built = result.built
    per_key: dict[uuid.UUID, bm.LinePlan] = dict(zip(built.line_keys, built.lines))
    per_account = dict(zip(built.line_keys, built.line_accounts))
    lines = []
    for line in result.lines:
        plan = per_key.get(line["billing_key"])
        lines.append(sch.PreviewLineRead(
            description=line["description"], source=line["source"], quantity_hundredths=line["quantity_hundredths"],
            unit_rappen=line["unit_rappen"], amount_rappen=line["amount_rappen"], vat_code=line["vat_code"],
            vat_rate_bp=line["vat_rate_bp"], minutes=plan.minutes if plan is not None else None,
            entries=len(plan.items) if plan is not None and plan.source == "time" else 0,
            income_account_id=per_account.get(line["billing_key"], (None, None))[0],
            income_account_source=per_account.get(line["billing_key"], (None, None))[1],
        ))
    return sch.PreviewRead(
        preview_hash=built.preview_hash, recipient_name=result.recipient_name, recipient_has_address=result.recipient_has_address,
        lines=lines, net_rappen=result.net_rappen, vat_rappen=result.vat_rappen, vat_breakdown=result.vat_breakdown,
        rounding_rappen=result.rounding_rappen, total_rappen=result.total_rappen, minutes_recorded=built.minutes_recorded,
        minutes_billed=built.minutes_billed, rounding_unit=int(time_service.settings_for(db, project.tenant_id).rounding_unit),
    )


@router.post("/projects/{project_id}/billing/drafts", response_model=sch.DraftCreated, status_code=201)
def billing_create_draft(project_id: uuid.UUID, payload: sch.DraftCreate, db: Session = Depends(get_db),
                         user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    _partner_access(user)
    project = _project(db, user, project_id, write=True)
    invoice = _atomic(db, lambda: svc.create_draft(db, user, project, _request(payload), expected_hash=payload.preview_hash))
    _commit(db)
    db.refresh(invoice)
    lines = len(invoice_service.lines_of(db, invoice.id))
    return sch.DraftCreated(invoice_id=invoice.public_id, total_rappen=int(invoice.total_rappen), lines=lines)


@router.get("/projects/{project_id}/billing/summary", response_model=sch.SummaryRead)
def billing_summary(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Nachkalkulation (Stunden Soll/Ist, offen/in Entwurf/verrechnet, Beträge) - ohne interne Kostensätze."""
    _read_access(user)
    project = _project(db, user, project_id)
    result = svc.summary(db, project)
    from_billing = svc.billing_invoice_ids(db, project)
    show_rates = user.can(P.BILLING_MANAGE) or svc.sees_details(db, user, project)
    # Rechnungsliste nur mit Leserecht Finanzen (Security-Review P8 N2)
    invoices = result.invoices if user.can(P.FINANCES_READ) else []
    return sch.SummaryRead(
        project_id=project.public_id, budget_minutes=result.budget_minutes, minutes_recorded=result.minutes_recorded,
        minutes_waiting=result.minutes_waiting, minutes_open=result.minutes_open, minutes_in_draft=result.minutes_in_draft,
        minutes_billed=result.minutes_billed, minutes_not_billable=result.minutes_not_billable, zero_entries=result.zero_entries,
        open_time_rappen=result.open_time_rappen, charges_open=result.charges_open, charges_open_rappen=result.charges_open_rappen,
        in_draft_rappen=result.in_draft_rappen, billed_rappen=result.billed_rappen,
        billed_retained_rappen=result.billed_retained_rappen, retained_lines=result.retained_lines,
        activities=[sch.ActivitySummaryRead(
            activity_id=g.activity.public_id, activity_name=g.activity.name, minutes_recorded=g.minutes_recorded,
            minutes_waiting=g.minutes_waiting, minutes_open=g.minutes_open, minutes_in_draft=g.minutes_in_draft,
            minutes_billed=g.minutes_billed, minutes_not_billable=g.minutes_not_billable, open_rappen=g.open_rappen,
            # Sätze wie die Zeiterfassung: nur Verrechnung bzw. Leitung/«Alle Zeiten» (Security-Review P8 N1)
            rates_rappen=sorted(g.rates) if show_rates else []) for g in result.activities],
        invoices=[sch.SummaryInvoiceRead(
            id=i.public_id, number=i.number, status=i.status, issue_date=i.issue_date, total_rappen=int(i.total_rappen),
            paid_rappen=int(i.paid_rappen), from_billing=i.id in from_billing) for i in invoices],
    )


# ── Leistungen einer Rechnung (Rechnungs-Editor) ─────────────────────────


def _invoice_view(db: Session, user: CurrentUser, invoice: Invoice) -> tuple[Project | None, bool, bool]:
    """(Projekt, Projekt sichtbar, Person/Text fremder Einträge sichtbar) für Leistungen einer Rechnung.

    Person und Text: Freigebende des Projekts bzw. «Alle Zeiten ansehen» (``sees_details``) - oder die Kasse
    (``finances.manage``), wenn die Beilage mit Personen gewählt ist und sie das Projekt sieht (sie versendet sie).
    Projekttitel nur, wenn das Projekt sichtbar ist (Security-Review P8 H1/M1)."""
    project = db.get(Project, invoice.project_id) if invoice.project_id is not None else None
    visible = (project is not None and project.tenant_id == invoice.tenant_id and user.has_feature(F.PROJECTS, write=False)
               and project_service.scope_for(db, user).allows(project))
    details = visible and project is not None and svc.sees_details(db, user, project)
    names = details or (visible and invoice.timesheet_mode == "full" and user.can(P.FINANCES_MANAGE))
    return project, visible, names


def _invoice_or_404(db: Session, user: CurrentUser, invoice_id: uuid.UUID) -> Invoice:
    invoice = public_id_service.get_by_public_id(db, Invoice, invoice_id, tenant_id=user.current_tenant_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@router.get("/finance/invoices/{invoice_id}/billing", response_model=sch.InvoiceBillingRead)
def invoice_billing(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    invoice = _invoice_or_404(db, user, invoice_id)
    project, visible, names = _invoice_view(db, user, invoice)
    lines = []
    for group in svc.invoice_billing(db, invoice):
        lines.append(sch.InvoiceBillingLineRead(
            billing_key=group.key, source=group.source, minutes=group.minutes,
            released=all(item.released_at is not None for item in group.items),
            entries=[sch.BillingEntryRead(id=e.public_id, work_date=e.work_date, rounded_minutes=int(e.rounded_minutes),
                                          person_name=e.person_name if names else None,
                                          description=e.description if names else None) for e in group.entries],
            charge_ids=[c.public_id for c in group.charges],
        ))
    return sch.InvoiceBillingRead(
        project_id=project.public_id if visible else None, project_number=int(project.number) if visible else None,
        project_title=project.title if visible else None, timesheet_mode=invoice.timesheet_mode, lines=lines,
    )


@router.post("/finance/invoices/{invoice_id}/billing/{billing_key}/remove", response_model=sch.ReleaseResult)
def remove_billing_line(invoice_id: uuid.UUID, billing_key: uuid.UUID, db: Session = Depends(get_db),
                        user: CurrentUser = Depends(get_current_user)):
    """Leistungs-Zeile aus dem Entwurf entfernen (Leistungen wieder frei): Kasse oder Verrechnung des sichtbaren Projekts."""
    require_any_permission(user, P.FINANCES_MANAGE, P.BILLING_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    if not user.can(P.FINANCES_MANAGE):
        require_feature(user, F.PROJECT_BILLING)
        require_feature(user, F.PROJECTS)
        project = db.get(Project, invoice.project_id) if invoice.project_id is not None else None
        if project is None or not project_service.scope_for(db, user).allows(project):
            raise HTTPException(status_code=404, detail="Invoice not found")
    released = _atomic(db, lambda: svc.remove_line(db, user, invoice, billing_key))
    _commit(db)
    return sch.ReleaseResult(released=released)


@router.put("/finance/invoices/{invoice_id}/timesheet-mode", response_model=sch.InvoiceBillingRead)
def set_timesheet_mode(invoice_id: uuid.UUID, payload: sch.TimesheetModeWrite, db: Session = Depends(get_db),
                       user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    if invoice.status == "cancelled" or not svc.invoice_billing(db, invoice):
        raise HTTPException(status_code=409, detail={"code": "billing_no_timesheet", "message": "Keine Zeit verrechnet"})
    invoice.timesheet_mode = payload.timesheet_mode
    AuditService().log(db, action="finance_invoice.timesheet_mode_changed", actor=user, tenant_id=invoice.tenant_id,
                       entity_type="invoice", entity_id=invoice.id, details={"mode": payload.timesheet_mode}, commit=False)
    _commit(db)
    return invoice_billing(invoice_id, db=db, user=user)


@router.get("/finance/invoices/{invoice_id}/timesheet.pdf")
def timesheet_pdf(invoice_id: uuid.UUID, persons: Annotated[bool | None, Query()] = None, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    """Beilage «Stundennachweis» zur Rechnung (Summen je Zeile = Rechnungszeile auf den Rappen)."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    invoice = _invoice_or_404(db, user, invoice_id)
    from app.documents import timesheet_pdf as pdf_module

    project, visible, names = _invoice_view(db, user, invoice)
    # Namen nur mit Recht (wie die Leistungen der Rechnung) und nie bei «ohne Personen»; Texte nur mit Recht oder
    # bei gewählter Beilage für die Kasse; Projekttitel nur bei sichtbarem Projekt (Security-Review P8 H1)
    details = visible and project is not None and svc.sees_details(db, user, project)
    show_persons = names and invoice.timesheet_mode != "no_persons" and persons is not False
    show_texts = details or (visible and invoice.timesheet_mode is not None and user.can(P.FINANCES_MANAGE))
    try:
        pdf = pdf_module.render(db, invoice, show_persons=show_persons, show_texts=show_texts, show_project=visible)
    except pdf_module.TimesheetError as exc:
        raise HTTPException(status_code=409, detail={"code": "billing_no_timesheet", "message": "Keine Zeit verrechnet"}) from exc
    AuditService().log(db, action="finance_invoice.timesheet_downloaded", actor=user, tenant_id=invoice.tenant_id,
                       entity_type="invoice", entity_id=invoice.id, details={"persons": show_persons, "texts": show_texts}, commit=False)
    _commit(db)
    name = (invoice.number or "Entwurf").replace("/", "-")
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="Stundennachweis-{name}.pdf"'})

