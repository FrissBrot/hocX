"""Verrechnung und Nachkalkulation (1.19 P8).

Ablauf (Brief 79): **Leistungen wählen** (freigegebene, verrechenbare, noch nicht verrechnete Zeiteinträge mit gerundeten
Minuten > 0 und offene Positionen von Hand) → **Vorschau** (dieselbe Rechnung wie der Entwurf, im Savepoint gerechnet und
verworfen; Fingerabdruck) → **Entwurf** über den vorhandenen Weg «Rechnung an Geschäftspartner» (GP3,
``invoice_service.create_draft``; keine zweite Rechnungslogik, MWST wie MW). Ausstellen bleibt bei der Kasse.

Regeln:

* Nur «nach Aufwand» (Entscheid 5). Eine Zeile je (Tätigkeit, Satz), Menge = Summe der gerundeten Minuten (Rundung je
  Eintrag, Entscheid 2), Positionen einzeln (``project_billing_math``).
* **Nie doppelt:** je Quelle höchstens eine aktive ``billing_item``-Zeile (Teil-Unique in der Datenbank); der Dienst
  sperrt zusätzlich Projekt und Quellen (``FOR UPDATE``) und vergleicht den Fingerabdruck der Vorschau.
* Zeit wird beim Erzeugen «verrechnet» (``time_entry.status = billed``), Positionen bekommen ``billed_at``. **Zeile
  entfernen** und **Entwurf löschen** geben frei (Zeilen werden gelöscht), **Storno** der Rechnung gibt frei
  (``released_at``, Spur bleibt), **Gutschrift** nicht (auch eine volle Gutschrift lässt die Leistung verrechnet).
* Satz und Menge sind eingefroren: die Zeile übernimmt sie bei jedem Speichern aus ``billing_item``.

Sicht und Rechte (Route prüft Recht/Feature, hier die Ressourcenregeln): Projekt sichtbar (``project_service``);
Einzelheiten eines Eintrags (Person, Text) nur für Freigebende des Projekts und «Alle Zeiten ansehen» - sonst nur
Datum und Minuten (``time_service.EntryAccess``). Keine internen Kostensätze (Entscheid 8).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.documents.locking import lock_row
from app.models.billing_entities import CHARGE_KINDS, CHARGE_UNITS, BillingItem, ProjectCharge
from app.models.entities import Invoice, InvoiceLine
from app.models.partner_entities import BusinessPartner
from app.models.project_entities import ENDED_STATUSES, Project
from app.models.time_entities import ActivityType, TimeEntry
from app.services import invoice_service, project_billing_math as bm, public_id_service, time_service
from app.services.audit_service import AuditService

DESCRIPTION_MAX = 200
# Höchstens so viele Leistungen je Entwurf (Laufzeit der zurückgestellten Invarianten, Finanz-Review P8 M4)
SELECTION_MAX = 1000
# Position «ohne MWST» (Code-Wert an der Position; NULL = MWST-Satz beim Verrechnen)
VAT_NONE = "none"
TIMESHEET_MODES = ("full", "no_persons")


class BillingError(ValueError):
    def __init__(self, code: str, *, status: int = 422, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail or {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db: Session, action: str, actor: CurrentUser | None, *, tenant_id: int, entity_type: str, entity_id: int | None,
           details: dict | None = None) -> None:
    AuditService().log(db, action=action, actor=actor, tenant_id=tenant_id, entity_type=entity_type, entity_id=entity_id,
                       details=details, commit=False)


def sees_details(db: Session, user: CurrentUser, project: Project) -> bool:
    """Person und Text eines fremden Zeiteintrags: nur Freigebende des Projekts oder «Alle Zeiten ansehen»."""
    return time_service.access_for(db, user).sees_amounts(project)


# ── Positionen von Hand ──────────────────────────────────────────────────


def _clean_charge(db: Session, tenant_id: int, values: dict[str, Any]) -> dict[str, Any]:
    kind = values.get("kind")
    unit = values.get("unit")
    if kind not in CHARGE_KINDS:
        raise BillingError("charge_kind")
    if unit not in CHARGE_UNITS:
        raise BillingError("charge_unit")
    raw = values.get("description")
    description = " ".join(str(raw).split()) if raw is not None else ""
    if not description or len(description) > DESCRIPTION_MAX or any(time_service._bad_char(c, multiline=False) for c in description):
        raise BillingError("charge_description")
    quantity = values.get("quantity_hundredths")
    unit_rappen = values.get("unit_rappen")
    if type(quantity) is not int or type(unit_rappen) is not int:
        raise BillingError("charge_amount")
    try:
        amount = bm.charge_amount_rappen(quantity, unit_rappen)
    except ValueError as exc:
        raise BillingError("charge_amount") from exc
    charge_date = values.get("charge_date")
    if not isinstance(charge_date, date) or not date(2000, 1, 1) <= charge_date <= date(2199, 12, 31):
        raise BillingError("charge_date")
    vat_code = values.get("vat_code") or None
    return {
        "kind": kind, "unit": unit, "description": description, "quantity_hundredths": quantity, "unit_rappen": unit_rappen,
        "amount_rappen": amount, "charge_date": charge_date, "vat_code": vat_code, "billable": bool(values.get("billable", True)),
    }


def _require_open_project(project: Project) -> None:
    if project.status in ENDED_STATUSES or project.archived_at is not None:
        raise BillingError("project_ended", status=409)


def list_charges(db: Session, project: Project) -> list[ProjectCharge]:
    return list(db.scalars(select(ProjectCharge).where(
        ProjectCharge.tenant_id == project.tenant_id, ProjectCharge.project_id == project.id
    ).order_by(ProjectCharge.charge_date, ProjectCharge.id)))


def get_charge(db: Session, project: Project, public_id: uuid.UUID) -> ProjectCharge | None:
    row = public_id_service.get_by_public_id(db, ProjectCharge, public_id, tenant_id=project.tenant_id)
    return row if row is not None and row.project_id == project.id else None


def create_charge(db: Session, user: CurrentUser, project: Project, values: dict[str, Any]) -> ProjectCharge:
    _require_open_project(project)
    clean = _clean_charge(db, project.tenant_id, values)
    row = ProjectCharge(tenant_id=project.tenant_id, project_id=project.id, created_by=user.user_id, updated_by=user.user_id, **clean)
    db.add(row)
    db.flush()
    _audit(db, "project_charge.created", user, tenant_id=project.tenant_id, entity_type="project_charge", entity_id=row.id,
           details={"project_id": project.id})
    return row


def update_charge(db: Session, user: CurrentUser, project: Project, row: ProjectCharge, values: dict[str, Any],
                  *, lock_version: int | None) -> ProjectCharge:
    row = lock_row(db, row)
    _require_open_project(project)
    if lock_version is not None and lock_version != row.lock_version:
        raise BillingError("version_conflict", status=409)
    if row.billed_at is not None:
        raise BillingError("charge_billed", status=409)
    for key, value in _clean_charge(db, project.tenant_id, values).items():
        setattr(row, key, value)
    row.lock_version += 1
    row.updated_by = user.user_id
    db.flush()
    _audit(db, "project_charge.updated", user, tenant_id=project.tenant_id, entity_type="project_charge", entity_id=row.id)
    return row


def delete_charge(db: Session, user: CurrentUser, project: Project, row: ProjectCharge) -> None:
    row = lock_row(db, row)
    if row.billed_at is not None:
        raise BillingError("charge_billed", status=409)
    if db.scalar(select(func.count()).select_from(BillingItem).where(BillingItem.tenant_id == row.tenant_id,
                                                                     BillingItem.charge_id == row.id)):
        # Spur einer stornierten Rechnung (Finanz-Review P8): nicht löschen, sondern auf «nicht verrechenbar» setzen
        raise BillingError("charge_has_history", status=409)
    _audit(db, "project_charge.deleted", user, tenant_id=project.tenant_id, entity_type="project_charge", entity_id=row.id)
    db.delete(row)
    db.flush()


@dataclass(frozen=True)
class SourceState:
    """Stand einer Leistung in der Verrechnung: open | draft | billed (+ Rechnung)."""

    state: str
    invoice_public_id: uuid.UUID | None = None
    invoice_number: str | None = None


def source_states(db: Session, tenant_id: int, *, time_ids: set[int] | None = None,
                  charge_ids: set[int] | None = None) -> dict[tuple[str, int], SourceState]:
    """Aktive Verrechnung je Quelle (Zeit/Position): im Entwurf oder verrechnet."""
    if not time_ids and not charge_ids:
        return {}
    conditions = []
    if time_ids:
        conditions.append(BillingItem.time_entry_id.in_(sorted(time_ids)))
    if charge_ids:
        conditions.append(BillingItem.charge_id.in_(sorted(charge_ids)))
    from sqlalchemy import or_

    rows = db.execute(
        select(BillingItem.source, BillingItem.time_entry_id, BillingItem.charge_id, Invoice.public_id, Invoice.status, Invoice.number)
        .outerjoin(Invoice, Invoice.id == BillingItem.invoice_id)
        .where(BillingItem.tenant_id == tenant_id, BillingItem.released_at.is_(None), or_(*conditions))
    ).all()
    result: dict[tuple[str, int], SourceState] = {}
    for source, time_id, charge_id, invoice_public_id, status, number in rows:
        key = ("time", int(time_id)) if source == "time" else ("charge", int(charge_id))
        result[key] = SourceState(state="draft" if status == "draft" else "billed", invoice_public_id=invoice_public_id,
                                  invoice_number=number)
    return result


# ── Offene Leistungen ────────────────────────────────────────────────────


@dataclass
class CandidateEntry:
    entry: TimeEntry
    selectable: bool
    reason: str | None  # waiting | not_billable | zero | draft | billed | rejected


@dataclass
class Candidates:
    project: Project
    until: date | None
    entries: list[CandidateEntry]
    activities: dict[int, ActivityType]
    charges: list[tuple[ProjectCharge, SourceState]]
    states: dict[tuple[str, int], SourceState]
    details: bool


def _entry_reason(entry: TimeEntry, states: dict[tuple[str, int], SourceState]) -> str | None:
    if entry.status == "billed":
        state = states.get(("time", entry.id))
        return state.state if state is not None else "billed"
    if entry.status == "rejected":
        return "rejected"
    if not entry.billable:
        return "not_billable"
    if entry.status in ("draft", "submitted"):
        return "waiting"
    if entry.rounded_minutes <= 0:
        return "zero"
    return None


def candidates(db: Session, user: CurrentUser, project: Project, until: date | None) -> Candidates:
    statement = select(TimeEntry).where(TimeEntry.tenant_id == project.tenant_id, TimeEntry.project_id == project.id)
    if until is not None:
        statement = statement.where(TimeEntry.work_date <= until)
    entries = list(db.scalars(statement.order_by(TimeEntry.work_date, TimeEntry.id)))
    charges = list_charges(db, project)
    if until is not None:
        charges = [row for row in charges if row.charge_date <= until]
    states = source_states(db, project.tenant_id, time_ids={e.id for e in entries if e.status == "billed"},
                           charge_ids={c.id for c in charges if c.billed_at is not None})
    activities = {row.id: row for row in db.scalars(select(ActivityType).where(
        ActivityType.tenant_id == project.tenant_id, ActivityType.id.in_({e.activity_type_id for e in entries} or {0})))}
    result = []
    for entry in entries:
        reason = _entry_reason(entry, states)
        result.append(CandidateEntry(entry=entry, selectable=reason is None, reason=reason))
    charge_rows = [(row, states.get(("charge", row.id), SourceState(state="open"))) for row in charges]
    return Candidates(project=project, until=until, entries=result, activities=activities, charges=charge_rows,
                      states=states, details=sees_details(db, user, project))


# ── Vorschau und Entwurf ─────────────────────────────────────────────────


@dataclass
class BillingRequest:
    entry_ids: list[uuid.UUID]
    charge_ids: list[uuid.UUID]
    book_public_id: uuid.UUID | None
    income_account_id: uuid.UUID
    vat_code: str | None = None
    message: str | None = None
    draft_issue_date: date | None = None
    service_date: date | None = None
    timesheet_mode: str | None = "no_persons"


@dataclass
class Built:
    project: Project
    partner: BusinessPartner
    book_id: int
    entries: list[TimeEntry]
    charges: list[ProjectCharge]
    lines: list[bm.LinePlan]
    line_keys: list[uuid.UUID]
    line_inputs: list[dict]
    specs: dict[uuid.UUID, tuple[str, int, int]]
    activities: dict[int, ActivityType]
    preview_hash: str
    minutes_recorded: int = 0
    minutes_billed: int = 0
    extras: dict = field(default_factory=dict)
    # Ertragskonto je Zeile (öffentliche ID) und Herkunft: «activity» (Konto der Tätigkeit), «billing» (gewählt) oder
    # «other_book» (gewählt, weil das Konto der Tätigkeit zu einem anderen Buch gehört)
    line_accounts: list[tuple[uuid.UUID, str]] = field(default_factory=list)


def _partner(db: Session, project: Project) -> BusinessPartner:
    if project.partner_id is None:
        raise BillingError("project_without_partner", status=409)
    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == project.tenant_id,
                                                      BusinessPartner.id == project.partner_id))
    if partner is None:
        raise BillingError("project_without_partner", status=409)
    return partner


def _book_id(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int:
    from app.models.entities import FinanceBook
    from app.services import finance_book_service

    if public_id is None:
        return finance_book_service.ensure_default(db, tenant_id).id
    book = public_id_service.get_by_public_id(db, FinanceBook, public_id, tenant_id=tenant_id)
    if book is None or getattr(book, "is_archived", False):
        raise BillingError("book_not_found", status=404)
    return book.id


def _load(db: Session, project: Project, request: BillingRequest, *, lock: bool) -> tuple[list[TimeEntry], list[ProjectCharge]]:
    entry_ids = list(dict.fromkeys(request.entry_ids))
    charge_ids = list(dict.fromkeys(request.charge_ids))
    if not entry_ids and not charge_ids:
        raise BillingError("nothing_selected")
    if len(entry_ids) + len(charge_ids) > SELECTION_MAX:
        raise BillingError("too_many_items", detail={"max": SELECTION_MAX})
    entries: list[TimeEntry] = []
    charges: list[ProjectCharge] = []
    if entry_ids:
        statement = select(TimeEntry).where(TimeEntry.tenant_id == project.tenant_id, TimeEntry.public_id.in_(entry_ids))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        entries = sorted(db.scalars(statement.order_by(TimeEntry.id)), key=lambda e: (e.work_date, e.id))
    if charge_ids:
        statement = select(ProjectCharge).where(ProjectCharge.tenant_id == project.tenant_id, ProjectCharge.public_id.in_(charge_ids))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        charges = list(db.scalars(statement))
        order = {pid: index for index, pid in enumerate(charge_ids)}
        charges.sort(key=lambda row: order[row.public_id])
    # Fremd, unbekannt oder anderes Projekt: dieselbe Antwort
    if len(entries) != len(entry_ids) or any(e.project_id != project.id for e in entries) \
            or len(charges) != len(charge_ids) or any(c.project_id != project.id for c in charges):
        raise BillingError("selection_invalid", status=404)
    taken = sum(1 for e in entries if e.status == "billed") + sum(1 for c in charges if c.billed_at is not None)
    if taken:
        raise BillingError("selection_taken", status=409, detail={"count": taken})
    blocked = sum(1 for e in entries if e.status != "approved" or not e.billable or e.rounded_minutes <= 0) \
        + sum(1 for c in charges if not c.billable)
    if blocked:
        raise BillingError("selection_not_billable", status=409, detail={"count": blocked})
    return entries, charges


def activity_accounts(db: Session, tenant_id: int, book_id: int, activities: dict[int, ActivityType]) -> dict[int, uuid.UUID]:
    """Ertragskonto je Tätigkeit, das in diesem Buch gilt (Migration 2460). Ein Konto eines anderen Buchs gilt hier
    nicht (Konten gehören zu einem Buch): die Zeile bucht dann auf das Konto der Verrechnung. Ein archiviertes oder
    ungültiges Konto im selben Buch wird NICHT still ersetzt - der Entwurf prüft es (``income_account_invalid``)."""
    from app.models.entities import LedgerAccount

    ids = {row.income_account_id for row in activities.values() if row.income_account_id is not None}
    if not ids:
        return {}
    accounts = {row.id: row for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant_id,
                                                                           LedgerAccount.id.in_(sorted(ids))))}
    result: dict[int, uuid.UUID] = {}
    for activity_id, activity in activities.items():
        account = accounts.get(activity.income_account_id) if activity.income_account_id is not None else None
        if account is not None and account.book_id == book_id:
            result[activity_id] = account.public_id
    return result


def _activity_order(activities: dict[int, ActivityType]) -> list[int]:
    return [row.id for row in sorted(activities.values(), key=lambda row: (row.sort_index, row.name.lower(), row.id))]


def build(db: Session, project: Project, request: BillingRequest, *, lock: bool = False) -> Built:
    if request.timesheet_mode not in (None, *TIMESHEET_MODES):
        raise BillingError("timesheet_mode")
    if project.billing_mode != "effort":
        # Entscheid 5: verrechnet wird nur «nach Aufwand»
        raise BillingError("project_not_billable", status=409)
    partner = _partner(db, project)
    book_id = _book_id(db, project.tenant_id, request.book_public_id)
    entries, charges = _load(db, project, request, lock=lock)
    activities = {row.id: row for row in db.scalars(select(ActivityType).where(
        ActivityType.tenant_id == project.tenant_id, ActivityType.id.in_({e.activity_type_id for e in entries} or {0})))}
    try:
        lines = bm.plan(
            [bm.TimeItem(key=e.id, activity=e.activity_type_id, rate_rappen=int(e.rate_rappen), minutes=int(e.rounded_minutes)) for e in entries],
            [bm.ChargeItem(key=c.id, quantity_hundredths=int(c.quantity_hundredths), unit_rappen=int(c.unit_rappen)) for c in charges],
            _activity_order(activities),
        )
    except OverflowError as exc:
        raise BillingError("too_many_lines", detail={"max": bm.MAX_INVOICE_LINES}) from exc
    except (ValueError, ArithmeticError) as exc:
        raise BillingError("amount_invalid") from exc
    charge_by_id = {c.id: c for c in charges}
    own_accounts = activity_accounts(db, project.tenant_id, book_id, activities)
    keys: list[uuid.UUID] = []
    inputs: list[dict] = []
    line_accounts: list[tuple[uuid.UUID, str]] = []
    specs: dict[uuid.UUID, tuple[str, int, int]] = {}
    for line in lines:
        # Schlüssel der Zeile: zufällig (gleiche Vorschau ergibt denselben Fingerabdruck ohne Schlüssel)
        key = uuid.uuid4()
        keys.append(key)
        account = request.income_account_id
        account_source = "billing"
        if line.source == "time":
            description = activities[line.activity].name
            vat_code = request.vat_code
            if line.activity in own_accounts:
                # Ertragskonto der Tätigkeit (Migration 2460); ohne eigenes Konto im Buch: Konto der Verrechnung
                account, account_source = own_accounts[line.activity], "activity"
            elif activities[line.activity].income_account_id is not None:
                # Konto der Tätigkeit gehört zu einem anderen Buch: Konto der Verrechnung, die Vorschau weist darauf
                # hin (Finanz-Review K1) - der Betrag bleibt gleich, nur das Konto ist ein anderes
                account_source = "other_book"
        else:
            charge = charge_by_id[line.items[0]]
            description = charge.description
            # «ohne MWST» an der Position ausdrücklich (Finanz-Review P8 M2); leer = Satz der Verrechnung
            vat_code = None if charge.vat_code == VAT_NONE else (charge.vat_code or request.vat_code)
        inputs.append({"description": description[:DESCRIPTION_MAX], "income_account_id": account,
                       "event_id": None, "vat_code": vat_code, "billing_key": key})
        line_accounts.append((account, account_source))
        specs[key] = (line.source, line.quantity_hundredths, line.unit_rappen)
    # Leistungsdatum (Art. 115 MWSTG, Finanz-Review P8 M1): ohne Angabe das späteste Datum der Leistungen; liegt ein
    # Satzwechsel zwischen frühester und spätester Leistung, eine Verrechnung je Satzperiode verlangen
    dates = [e.work_date for e in entries] + [c.charge_date for c in charges]
    service_date = request.service_date or max(dates)
    from app.models.entities import FinanceBook
    from app.services import invoice_vat_service

    book = db.get(FinanceBook, book_id)
    codes = {i["vat_code"] for i in inputs if i["vat_code"]}
    if book is not None and book.vat_enabled and codes:
        for code in codes:
            first = invoice_vat_service.rate_for(db, book_id, code, min(dates))
            last = invoice_vat_service.rate_for(db, book_id, code, max(dates))
            if (first.rate_bp if first else None) != (last.rate_bp if last else None):
                raise BillingError("vat_rate_change_in_selection")
    request.service_date = service_date
    fingerprint = bm.preview_hash({
        "project": str(project.public_id), "partner": partner.id, "book": book_id,
        "entries": sorted((str(e.public_id), e.status, int(e.rounded_minutes), int(e.rate_rappen), e.activity_type_id, e.billable)
                          for e in entries),
        "charges": sorted((str(c.public_id), int(c.lock_version), int(c.quantity_hundredths), int(c.unit_rappen), c.vat_code, c.billable)
                          for c in charges),
        "names": sorted((a.id, a.name) for a in activities.values()),
        # Konto je Tätigkeit: eine Änderung zwischen Vorschau und Entwurf macht die Vorschau ungültig
        "activity_accounts": sorted((activity_id, str(account)) for activity_id, account in own_accounts.items()),
        "account": str(request.income_account_id), "vat": request.vat_code, "message": request.message,
        "issue": request.draft_issue_date, "service": request.service_date, "timesheet": request.timesheet_mode,
    })
    return Built(project=project, partner=partner, book_id=book_id, entries=entries, charges=charges, lines=lines,
                 line_keys=keys, line_inputs=inputs, specs=specs, activities=activities, preview_hash=fingerprint,
                 minutes_recorded=sum(int(e.minutes) for e in entries), minutes_billed=sum(int(e.rounded_minutes) for e in entries),
                 line_accounts=line_accounts)


def _create_invoice(db: Session, user: CurrentUser, built: Built, request: BillingRequest) -> Invoice:
    try:
        invoice = invoice_service.create_draft(
            db, tenant_id=built.project.tenant_id, book_id=built.book_id, actor_user_id=user.user_id,
            recipient_user_public_id=None, third_party=None, currency="CHF", message=request.message,
            event_public_id=None, line_inputs=built.line_inputs, draft_issue_date=request.draft_issue_date,
            recipient_partner_public_id=built.partner.public_id, project_id=built.project.id,
            service_date=request.service_date, billing_specs=built.specs,
        )
    except invoice_service.InvoiceError as exc:
        raise BillingError(exc.code) from exc
    invoice.timesheet_mode = request.timesheet_mode if built.entries else None
    db.flush()
    return invoice


@dataclass
class Preview:
    built: Built
    lines: list[dict]
    total_rappen: int
    net_rappen: int
    vat_rappen: int | None
    vat_breakdown: list[dict] | None
    rounding_rappen: int
    recipient_name: str
    recipient_has_address: bool


def preview(db: Session, user: CurrentUser, project: Project, request: BillingRequest) -> Preview:
    """Vorschau = derselbe Entwurf, im Savepoint gerechnet und verworfen (Vorschau und Entwurf zeigen dieselben Beträge)."""
    built = build(db, project, request)
    savepoint = db.begin_nested()
    try:
        invoice = _create_invoice(db, user, built, request)
        lines = [{"description": l.description, "quantity_hundredths": int(round(l.quantity * 100)), "unit_rappen": int(l.unit_rappen),
                  "amount_rappen": int(l.amount_rappen), "vat_code": l.vat_code, "vat_rate_bp": l.vat_rate_bp,
                  "source": l.billing_source, "billing_key": l.billing_key}
                 for l in invoice_service.lines_of(db, invoice.id)]
        snapshot = invoice.recipient_snapshot or {}
        result = Preview(
            built=built, lines=lines, total_rappen=int(invoice.total_rappen),
            net_rappen=int(invoice.net_rappen if invoice.net_rappen is not None else sum(l["amount_rappen"] for l in lines)),
            vat_rappen=int(invoice.vat_rappen) if invoice.vat_rappen is not None else None,
            vat_breakdown=list(invoice.vat_breakdown) if invoice.vat_breakdown is not None else None,
            rounding_rappen=int(invoice.payable_rounding_rappen or 0),
            recipient_name=str(snapshot.get("name") or ""),
            recipient_has_address=bool(snapshot.get("street") and snapshot.get("postal_code") and snapshot.get("town")),
        )
    finally:
        savepoint.rollback()
    if sum(l["amount_rappen"] for l in result.lines) != bm.lines_total_rappen(built.lines):
        raise BillingError("amount_invalid")
    return result


def create_draft(db: Session, user: CurrentUser, project: Project, request: BillingRequest, *, expected_hash: str) -> Invoice:
    """Entwurf aus den gewählten Leistungen. Sperrt Projekt und Quellen; lehnt ab, wenn sich seit der Vorschau etwas
    geändert hat (``preview_stale``) oder eine Leistung inzwischen verrechnet ist (``selection_taken``)."""
    project = lock_row(db, project)
    built = build(db, project, request, lock=True)
    if built.preview_hash != expected_hash:
        raise BillingError("preview_stale", status=409)
    invoice = _create_invoice(db, user, built, request)
    now = _now()
    line_of: dict[tuple[str, int], uuid.UUID] = {}
    for key, line in zip(built.line_keys, built.lines):
        for item in line.items:
            line_of[(line.source, int(item))] = key
    for entry in built.entries:
        db.add(BillingItem(
            tenant_id=project.tenant_id, invoice_id=invoice.id, project_id=project.id, line_key=line_of[("time", entry.id)],
            source="time", time_entry_id=entry.id, activity_type_id=entry.activity_type_id, minutes=int(entry.rounded_minutes),
            quantity_hundredths=bm.time_math.hours_hundredths(int(entry.rounded_minutes)), unit_rappen=int(entry.rate_rappen),
            created_by=user.user_id,
        ))
        entry.status = "billed"
        entry.billed_at = now
    for charge in built.charges:
        db.add(BillingItem(
            tenant_id=project.tenant_id, invoice_id=invoice.id, project_id=project.id, line_key=line_of[("charge", charge.id)],
            source="charge", charge_id=charge.id, quantity_hundredths=int(charge.quantity_hundredths),
            unit_rappen=int(charge.unit_rappen), created_by=user.user_id,
        ))
        charge.billed_at = now
    db.flush()
    _audit(db, "project_billing.draft_created", user, tenant_id=project.tenant_id, entity_type="invoice", entity_id=invoice.id,
           details={"project_id": project.id, "time_entries": len(built.entries), "charges": len(built.charges),
                    "lines": len(built.lines)})
    return invoice


# ── Freigeben ────────────────────────────────────────────────────────────


def _release_sources(db: Session, items: list[BillingItem]) -> None:
    time_ids = [item.time_entry_id for item in items if item.time_entry_id is not None]
    charge_ids = [item.charge_id for item in items if item.charge_id is not None]
    if time_ids:
        for entry in db.scalars(select(TimeEntry).where(TimeEntry.id.in_(time_ids)).order_by(TimeEntry.id).with_for_update()):
            entry.status = "approved"
            entry.billed_at = None
    if charge_ids:
        for charge in db.scalars(select(ProjectCharge).where(ProjectCharge.id.in_(charge_ids)).order_by(ProjectCharge.id).with_for_update()):
            charge.billed_at = None


def _items(db: Session, invoice: Invoice, *, key: uuid.UUID | None = None, active: bool = True) -> list[BillingItem]:
    statement = select(BillingItem).where(BillingItem.tenant_id == invoice.tenant_id, BillingItem.invoice_id == invoice.id)
    if key is not None:
        statement = statement.where(BillingItem.line_key == key)
    if active:
        statement = statement.where(BillingItem.released_at.is_(None))
    return list(db.scalars(statement.order_by(BillingItem.id)))


def release_for_delete(db: Session, invoice: Invoice, *, reason: str = "draft_deleted") -> int:
    """Entwurf wird gelöscht: Leistungen frei, ihre Zeilen weg (der Aufrufer löscht danach die Rechnung). ``reason``
    «retention»: die Aufbewahrungs-Löschung entfernt einen alten Entwurf (finance_retention_service)."""
    items = _items(db, invoice)
    if not items:
        return 0
    _release_sources(db, items)
    for item in items:
        db.delete(item)
    db.flush()
    _audit(db, "project_billing.items_released", None, tenant_id=invoice.tenant_id, entity_type="invoice", entity_id=invoice.id,
           details={"reason": reason, "items": len(items)})
    return len(items)


def release_for_cancel(db: Session, invoice: Invoice) -> int:
    """Storno: Leistungen frei, die Zeilen bleiben als Spur (``released_at``)."""
    items = _items(db, invoice)
    if not items:
        return 0
    now = _now()
    for item in items:
        item.released_at = now
        item.released_reason = "cancelled"
    db.flush()
    _release_sources(db, items)
    db.flush()
    _audit(db, "project_billing.items_released", None, tenant_id=invoice.tenant_id, entity_type="invoice", entity_id=invoice.id,
           details={"reason": "cancelled", "items": len(items)})
    return len(items)


def remove_line(db: Session, user: CurrentUser, invoice: Invoice, key: uuid.UUID) -> int:
    """Leistungs-Zeile aus dem Entwurf entfernen: Leistungen frei, übrige Zeilen bleiben (Text, Konto, MWST)."""
    invoice = lock_row(db, invoice)
    if invoice.status != "draft":
        raise BillingError("not_draft", status=409)
    lines = invoice_service.lines_of(db, invoice.id)
    if not any(line.billing_key == key for line in lines):
        raise BillingError("line_not_found", status=404)
    remaining = [line for line in lines if line.billing_key != key]
    if not remaining:
        raise BillingError("last_line", status=409)
    items = _items(db, invoice, key=key)
    _release_sources(db, items)
    for item in items:
        db.delete(item)
    db.flush()
    income_public = {}
    from app.models.entities import Event, LedgerAccount

    for line in remaining:
        if line.income_account_id is not None and line.income_account_id not in income_public:
            income_public[line.income_account_id] = public_id_service.resolve_public_id(db, LedgerAccount, line.income_account_id)
    inputs = [{
        "description": line.description, "quantity": float(line.quantity), "unit_rappen": int(line.unit_rappen),
        "income_account_id": income_public.get(line.income_account_id),
        "event_id": public_id_service.resolve_public_id(db, Event, line.event_id) if line.event_id is not None else None,
        "vat_code": line.vat_code, "billing_key": line.billing_key,
    } for line in remaining]
    try:
        invoice_service._replace_lines(db, invoice, inputs, actor_user_id=user.user_id)
    except invoice_service.InvoiceError as exc:
        raise BillingError(exc.code) from exc
    invoice.updated_by = user.user_id
    db.flush()
    _audit(db, "project_billing.items_released", user, tenant_id=invoice.tenant_id, entity_type="invoice", entity_id=invoice.id,
           details={"reason": "line_removed", "items": len(items)})
    return len(items)


# ── Lesen: Leistungen einer Rechnung, Nachkalkulation ────────────────────


@dataclass
class InvoiceBillingLine:
    key: uuid.UUID
    source: str
    minutes: int
    items: list[BillingItem]
    entries: list[TimeEntry]
    charges: list[ProjectCharge]


def invoice_billing(db: Session, invoice: Invoice) -> list[InvoiceBillingLine]:
    """Leistungen je erzeugter Zeile (auch freigegebene nach Storno, als Spur)."""
    items = _items(db, invoice, active=False)
    if not items:
        return []
    entries = {e.id: e for e in db.scalars(select(TimeEntry).where(
        TimeEntry.tenant_id == invoice.tenant_id, TimeEntry.id.in_([i.time_entry_id for i in items if i.time_entry_id] or [0])))}
    charges = {c.id: c for c in db.scalars(select(ProjectCharge).where(
        ProjectCharge.tenant_id == invoice.tenant_id, ProjectCharge.id.in_([i.charge_id for i in items if i.charge_id] or [0])))}
    groups: dict[uuid.UUID, InvoiceBillingLine] = {}
    for item in items:
        group = groups.setdefault(item.line_key, InvoiceBillingLine(key=item.line_key, source=item.source, minutes=0, items=[],
                                                                    entries=[], charges=[]))
        group.items.append(item)
        if item.time_entry_id is not None:
            group.minutes += int(item.minutes or 0)
            group.entries.append(entries[item.time_entry_id])
        if item.charge_id is not None:
            group.charges.append(charges[item.charge_id])
    for group in groups.values():
        group.entries.sort(key=lambda e: (e.work_date, e.id))
    return list(groups.values())


@dataclass
class ActivitySummary:
    activity: ActivityType
    minutes_recorded: int = 0
    minutes_waiting: int = 0
    minutes_open: int = 0
    minutes_in_draft: int = 0
    minutes_billed: int = 0
    minutes_not_billable: int = 0
    open_rappen: int = 0
    rates: set[int] = field(default_factory=set)


@dataclass
class Summary:
    budget_minutes: int | None
    minutes_recorded: int
    minutes_waiting: int
    minutes_open: int
    minutes_in_draft: int
    minutes_billed: int
    minutes_not_billable: int
    zero_entries: int
    open_time_rappen: int
    charges_open: int
    charges_open_rappen: int
    in_draft_rappen: int
    billed_rappen: int
    activities: list[ActivitySummary]
    invoices: list[Invoice]
    # Anteil an billed_rappen aus Rechnungen, die die Aufbewahrung gelöscht hat (E13), und Anzahl solcher Zeilen
    billed_retained_rappen: int = 0
    retained_lines: int = 0


def retained_lines(db: Session, project: Project) -> list[tuple[uuid.UUID, str, int, int]]:
    """Rechnungszeilen gelöschter Rechnungen (Aufbewahrung, ``billing_item.invoice_id`` NULL, Leistung aktiv): je
    Zeile (``line_key``) Quelle, Menge in Hundertsteln und Satz. Ein Entwurf wird nie so gelöscht (Leistungen werden
    vorher freigegeben, Trigger HX006), ein Storno gibt frei (``released_at``) - beides zählt darum nicht."""
    rows = db.execute(
        select(BillingItem.line_key, BillingItem.source, BillingItem.unit_rappen, func.sum(BillingItem.quantity_hundredths))
        .where(BillingItem.tenant_id == project.tenant_id, BillingItem.project_id == project.id, BillingItem.invoice_id.is_(None),
               BillingItem.released_at.is_(None))
        .group_by(BillingItem.line_key, BillingItem.source, BillingItem.unit_rappen)
    ).all()
    return [(key, source, int(quantity), int(unit)) for key, source, unit, quantity in rows]


def retained_amount_rappen(lines: list[tuple[uuid.UUID, str, int, int]]) -> int:
    """Betrag der Zeilen gelöschter Rechnungen: je Zeile Menge × Satz, kaufmännisch auf den Rappen - dieselbe Formel
    wie die Rechnungszeile (``invoice_math.line_amount_rappen``, Invariante HX016), danach summiert."""
    return sum(bm.invoice_math.line_amount_rappen(quantity, unit) for _key, _source, quantity, unit in lines)


def summary(db: Session, project: Project) -> Summary:
    """Nachkalkulation: Stunden Soll/Ist, offen/in Entwurf/verrechnet (Minuten und Rappen) - ohne interne Kostensätze.
    Gleiche Rechnung wie ``v_assistant_project_billing`` (Test vergleicht beide)."""
    entries = list(db.scalars(select(TimeEntry).where(TimeEntry.tenant_id == project.tenant_id, TimeEntry.project_id == project.id)))
    states = source_states(db, project.tenant_id, time_ids={e.id for e in entries if e.status == "billed"})
    activities = {row.id: row for row in db.scalars(select(ActivityType).where(
        ActivityType.tenant_id == project.tenant_id, ActivityType.id.in_({e.activity_type_id for e in entries} or {0})))}
    per: dict[int, ActivitySummary] = {}
    open_rows: list[tuple[int, int, int]] = []
    zero = 0
    for entry in entries:
        group = per.setdefault(entry.activity_type_id, ActivitySummary(activity=activities[entry.activity_type_id]))
        if entry.status == "rejected":
            continue
        group.minutes_recorded += int(entry.minutes)
        if not entry.billable:
            group.minutes_not_billable += int(entry.minutes)
            continue
        if entry.status in ("draft", "submitted"):
            group.minutes_waiting += int(entry.rounded_minutes)
        elif entry.status == "approved":
            group.minutes_open += int(entry.rounded_minutes)
            group.rates.add(int(entry.rate_rappen))
            open_rows.append((entry.activity_type_id, int(entry.rate_rappen), int(entry.rounded_minutes)))
            if entry.rounded_minutes == 0:
                zero += 1
        elif entry.status == "billed":
            state = states.get(("time", entry.id))
            if state is not None and state.state == "draft":
                group.minutes_in_draft += int(entry.rounded_minutes)
            else:
                group.minutes_billed += int(entry.rounded_minutes)
    for activity_id, group in per.items():
        group.open_rappen = bm.open_amount_rappen([row for row in open_rows if row[0] == activity_id])
    charges = [row for row in list_charges(db, project) if row.billable and row.billed_at is None]
    lines = db.execute(
        select(Invoice.status, func.coalesce(func.sum(InvoiceLine.amount_rappen), 0))
        .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
        .where(Invoice.tenant_id == project.tenant_id, Invoice.project_id == project.id, InvoiceLine.billing_key.is_not(None))
        .group_by(Invoice.status)
    ).all()
    in_draft = sum(int(amount) for status, amount in lines if status == "draft")
    # E13: nach der Aufbewahrungs-Löschung fehlen die Rechnungszeilen - der Betrag kommt aus der Verrechnung
    retained = retained_lines(db, project)
    retained_rappen = retained_amount_rappen(retained)
    billed = sum(int(amount) for status, amount in lines if status not in ("draft", "cancelled")) + retained_rappen
    invoices = list(db.scalars(select(Invoice).where(Invoice.tenant_id == project.tenant_id, Invoice.project_id == project.id)
                               .order_by(Invoice.issue_date.desc().nulls_first(), Invoice.id.desc()).limit(100)))
    ordered = sorted(per.values(), key=lambda g: (g.activity.sort_index, g.activity.name.lower(), g.activity.id))
    return Summary(
        budget_minutes=project.budget_minutes,
        minutes_recorded=sum(g.minutes_recorded for g in ordered), minutes_waiting=sum(g.minutes_waiting for g in ordered),
        minutes_open=sum(g.minutes_open for g in ordered), minutes_in_draft=sum(g.minutes_in_draft for g in ordered),
        minutes_billed=sum(g.minutes_billed for g in ordered), minutes_not_billable=sum(g.minutes_not_billable for g in ordered),
        zero_entries=zero, open_time_rappen=bm.open_amount_rappen(open_rows), charges_open=len(charges),
        charges_open_rappen=sum(int(c.amount_rappen) for c in charges), in_draft_rappen=in_draft, billed_rappen=billed,
        activities=ordered, invoices=invoices, billed_retained_rappen=retained_rappen, retained_lines=len({key for key, *_ in retained}),
    )


def billing_invoice_ids(db: Session, project: Project) -> set[int]:
    """Rechnungen des Projekts, die aus der Verrechnung entstanden sind."""
    return set(db.scalars(select(BillingItem.invoice_id).where(
        BillingItem.tenant_id == project.tenant_id, BillingItem.project_id == project.id, BillingItem.invoice_id.is_not(None)
    ).distinct()))


# ── Prüflauf ─────────────────────────────────────────────────────────────


def check_tenant(db: Session, tenant_id: int) -> int:
    """Unabhängige Nachrechnung (Tageslauf): je Rechnung mit Leistungen Zeilenbetrag = Menge × Satz aus den Leistungen
    (über ``time_math``, nicht die Datenbankformel), Zeitquelle «verrechnet» genau mit aktiver Leistung. Anzahl Abweichungen."""
    problems = 0
    items = list(db.scalars(select(BillingItem).where(BillingItem.tenant_id == tenant_id)))
    by_line: dict[tuple[int, uuid.UUID], list[BillingItem]] = {}
    for item in items:
        if item.invoice_id is not None:
            by_line.setdefault((item.invoice_id, item.line_key), []).append(item)
    if by_line:
        lines = {(l.invoice_id, l.billing_key): l for l in db.scalars(select(InvoiceLine).where(
            InvoiceLine.tenant_id == tenant_id, InvoiceLine.billing_key.is_not(None)))}
        for key, group in by_line.items():
            line = lines.get(key)
            if line is None:
                problems += 1
                continue
            rate = {int(i.unit_rappen) for i in group}
            if len(rate) != 1:
                problems += 1
                continue
            (unit,) = rate
            if group[0].source == "time":
                minutes = sum(int(i.minutes or 0) for i in group)
                expected = bm.time_math.amount_rappen(minutes, unit)
                quantity = bm.time_math.hours_hundredths(minutes)
            else:
                quantity = sum(int(i.quantity_hundredths) for i in group)
                expected = bm.charge_amount_rappen(quantity, unit)
            if int(line.amount_rappen) != expected or int(round(line.quantity * 100)) != quantity or int(line.unit_rappen) != unit:
                problems += 1
    active_time = {i.time_entry_id for i in items if i.time_entry_id is not None and i.released_at is None}
    billed = set(db.scalars(select(TimeEntry.id).where(TimeEntry.tenant_id == tenant_id, TimeEntry.status == "billed")))
    problems += len(active_time ^ billed)
    active_charges = {i.charge_id for i in items if i.charge_id is not None and i.released_at is None}
    billed_charges = set(db.scalars(select(ProjectCharge.id).where(ProjectCharge.tenant_id == tenant_id,
                                                                    ProjectCharge.billed_at.is_not(None))))
    problems += len(active_charges ^ billed_charges)
    return problems
