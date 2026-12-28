"""Auslagen (1.20 K13 FU4): eigene Ausgaben mit Belegen einreichen, durch eine andere Person freigeben, auszahlen.

Bau-Prüfung ``release-1.20/fundament-BAU-PRUEFUNG.md`` §4, Entscheide Nutzer 28.12.2026 (E2–E4, E6, E11–E14 je a):

* **Einreichen** (Recht ``expenses.submit``): Entwurf mit Positionen (Datum, Text, Betrag) und je Position mindestens
  einem Beleg (Upload-Pipeline: Grösse, Magic-Bytes, ClamAV, Kontingent), optional Projekt und IBAN. Einreichen öffnet
  eine «Anfrage mit Entscheid» (Art ``expense_claim``) bzw. reicht nach einer Rückfrage eine neue Fassung ein.
* **Entscheiden** (Recht ``expenses.decide``, nie die eigene Auslage, zweiter Faktor): die entscheidende Person wählt
  je Position das Aufwandkonto (Betrag und Inhalt sind nicht änderbar, E14) und gibt frei, weist zurück oder fragt zurück.
* **Buchen** bei der Freigabe, in derselben Transaktion: hocX legt eine Lieferantenrechnung an die Person an (Partner
  «Mitglied» mit Rolle Kreditor), erfasst sie (doppelte Buchhaltung: «Aufwand an Kreditoren» zum Datum der letzten
  Ausgabe; Kassenbuch: offener Posten) und gibt sie frei (die Freigabe der Auslage ist das zweite Augenpaar). Die
  Belege hängen danach auch an der Rechnung. Rechenkern und Buchungslogik sind die der Lieferantenrechnungen
  (``supplier_invoice_service``), nichts wird hier neu gerechnet.
* **Auszahlen** (``finances.manage``): bar bzw. von Hand von einem Geldkonto (Zahlung der Lieferantenrechnung) oder als
  Zeile in einem Zahlungsauftrag (pain.001). «Ausbezahlt» ist die Lieferantenrechnung im Status «bezahlt».

Der Hash einer Fassung umfasst Zweck, Projekt, IBAN, Positionen und Beleg-Dateien - nicht Buch und Aufwandkonten (die
wählt die entscheidende Person; ihr Stand ist über ``lock_version`` an den Entscheid gebunden, Security-Review FU4).
Nicht in 1.20: Vorsteuer (Positionen ohne Steuercode, vorsichtig: ganzer Betrag als Aufwand) und ein eigener
Kontoinhaber (Empfänger ist immer die Person selbst).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser
from app.core.swiss_date import swiss_today
from app.models import ApprovalRequest, FinanceBook, LedgerAccount
from app.models.entities import FinanceAccount, FinanceReceipt, StoredFile
from app.models.expense_entities import EDITABLE_STATUSES, ExpenseClaim, ExpenseClaimFile, ExpenseClaimLine
from app.models.partner_entities import BusinessPartner
from app.models.supplier_invoice_entities import SupplierInvoice
from app.services import approval_service, public_id_service, qr_bill

KIND = "expense_claim"
MAX_LINES = 50
MAX_FILES = 20
TITLE_MAX = 200
LINE_TEXT_MAX = 200
MAX_LINE_RAPPEN = 1_000_000_000


class ExpenseError(ValueError):
    def __init__(self, code: str, status: int = 422, field: str | None = None, params: dict | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.field = field
        self.params = params or {}


@dataclass
class LineInput:
    id: uuid.UUID | None
    spent_on: date
    description: str
    amount_rappen: int


@dataclass
class ClaimInput:
    title: str
    project_id: uuid.UUID | None
    payee_iban: str | None
    lines: list[LineInput]


def _now() -> datetime:
    return datetime.now(UTC)


def _text(value: str | None, *, limit: int, field: str, required: bool) -> str | None:
    text = " ".join((value or "").split())
    if not text:
        if required:
            raise ExpenseError(f"{field}_required", field=field)
        return None
    if len(text) > limit or any(ord(ch) < 32 for ch in text):
        raise ExpenseError(f"{field}_invalid", field=field)
    return text


def _iban(value: str | None) -> str | None:
    raw = (value or "").replace(" ", "").upper()
    if not raw:
        return None
    try:
        return qr_bill.normalize_iban(raw)
    except qr_bill.QrBillError as exc:
        raise ExpenseError("iban_invalid", field="payee_iban") from exc


# ── Lesen ────────────────────────────────────────────────────────────────────────────────────


def get(db: Session, tenant_id: int, public_id: uuid.UUID) -> ExpenseClaim | None:
    return public_id_service.get_by_public_id(db, ExpenseClaim, public_id, tenant_id=tenant_id)


def lines_of(db: Session, claim: ExpenseClaim) -> list[ExpenseClaimLine]:
    return list(db.scalars(select(ExpenseClaimLine).where(
        ExpenseClaimLine.claim_id == claim.id, ExpenseClaimLine.tenant_id == claim.tenant_id).order_by(ExpenseClaimLine.position)).all())


def files_of(db: Session, claim: ExpenseClaim) -> list[tuple[ExpenseClaimFile, StoredFile]]:
    return [tuple(row) for row in db.execute(
        select(ExpenseClaimFile, StoredFile).join(StoredFile, StoredFile.id == ExpenseClaimFile.stored_file_id)
        .where(ExpenseClaimFile.claim_id == claim.id, ExpenseClaimFile.tenant_id == claim.tenant_id, StoredFile.tenant_id == claim.tenant_id)
        .order_by(ExpenseClaimFile.created_at, ExpenseClaimFile.id)
    ).all()]


def request_of(db: Session, claim: ExpenseClaim) -> ApprovalRequest | None:
    return approval_service.for_subject(db, claim.tenant_id, KIND, claim.id)


def is_owner(user: CurrentUser, claim: ExpenseClaim) -> bool:
    return claim.requested_by is not None and claim.requested_by == user.user_id and claim.tenant_id == user.current_tenant_id


def can_view(user: CurrentUser, claim: ExpenseClaim, request: ApprovalRequest | None) -> bool:
    """Eigene Auslage, oder (eingereicht) wer sie entscheiden darf, oder die Kasse (auszahlen, nachsehen)."""
    if claim.tenant_id != user.current_tenant_id:
        return False
    if is_owner(user, claim):
        return True
    if claim.status == "draft":
        return False
    return (request is not None and approval_service.can_decide(user, request)) or user.can(P.FINANCES_MANAGE) or user.can(P.EXPENSES_DECIDE)


def mine(db: Session, user: CurrentUser) -> list[ExpenseClaim]:
    return list(db.scalars(select(ExpenseClaim).where(
        ExpenseClaim.tenant_id == user.current_tenant_id, ExpenseClaim.requested_by == user.user_id,
    ).order_by(ExpenseClaim.updated_at.desc(), ExpenseClaim.id.desc()).limit(200)).all())


def paid(db: Session, claim: ExpenseClaim) -> bool:
    if claim.supplier_invoice_id is None:
        return False
    invoice = db.get(SupplierInvoice, claim.supplier_invoice_id)
    return invoice is not None and invoice.status == "paid"


# ── Entwurf ──────────────────────────────────────────────────────────────────────────────────


def _lock(db: Session, claim: ExpenseClaim) -> ExpenseClaim:
    locked = db.scalar(select(ExpenseClaim).where(ExpenseClaim.id == claim.id, ExpenseClaim.tenant_id == claim.tenant_id)
                       .with_for_update().execution_options(populate_existing=True))
    if locked is None:
        raise ExpenseError("not_found", status=404)
    return locked


def _project_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None) -> int | None:
    if public_id is None:
        return None
    from app.services import project_service

    if F.PROJECTS not in user.current_tenant_features:
        raise ExpenseError("project_not_found", field="project_id")
    project = project_service.get_visible(db, user, public_id)
    if project is None:
        raise ExpenseError("project_not_found", field="project_id")
    return project.id


def _apply(db: Session, user: CurrentUser, claim: ExpenseClaim, data: ClaimInput) -> None:
    claim.title = _text(data.title, limit=TITLE_MAX, field="title", required=True)
    claim.project_id = _project_id(db, user, data.project_id)
    claim.payee_iban = _iban(data.payee_iban)
    if not data.lines:
        raise ExpenseError("no_lines", field="lines")
    if len(data.lines) > MAX_LINES:
        raise ExpenseError("too_many_lines", field="lines")
    existing = {line.public_id: line for line in lines_of(db, claim)}
    keep: set[uuid.UUID] = set()
    prepared = []
    for raw in data.lines:
        description = _text(raw.description, limit=LINE_TEXT_MAX, field="line_description", required=True)
        if type(raw.amount_rappen) is not int or not 1 <= raw.amount_rappen <= MAX_LINE_RAPPEN:
            raise ExpenseError("line_amount", field="lines")
        if raw.spent_on > swiss_today():
            raise ExpenseError("line_date_future", field="lines")
        if raw.id is not None:
            if raw.id not in existing:
                raise ExpenseError("line_not_found", field="lines")
            keep.add(raw.id)
        prepared.append((raw, description))
    for public_id, line in existing.items():
        if public_id not in keep:
            db.delete(line)  # Belege dieser Position bleiben an der Auslage (line_id → NULL)
    db.flush()
    # Positionen umnummerieren ohne Kollision der Eindeutigkeit (claim, position): zuerst hinter den gültigen Bereich
    for offset, line in enumerate(existing[pid] for pid in keep):
        line.position = MAX_LINES + 1 + offset
    db.flush()
    for position, (raw, description) in enumerate(prepared, start=1):
        if raw.id is not None:
            line = existing[raw.id]
        else:
            line = ExpenseClaimLine(tenant_id=claim.tenant_id, claim_id=claim.id)
            db.add(line)
        line.position = position
        line.spent_on = raw.spent_on
        line.description = description
        line.amount_rappen = raw.amount_rappen
        line.expense_account_id = None
    claim.total_rappen = sum(raw.amount_rappen for raw, _ in prepared)
    claim.updated_at = _now()
    claim.lock_version += 1
    db.flush()


def create(db: Session, user: CurrentUser, data: ClaimInput) -> ExpenseClaim:
    from app.services import finance_book_service

    book = finance_book_service.ensure_default(db, user.current_tenant_id)
    claim = ExpenseClaim(tenant_id=user.current_tenant_id, book_id=book.id, requested_by=user.user_id, status="draft",
                         title="-", currency=book.currency or "CHF", total_rappen=0)
    db.add(claim)
    db.flush()
    _apply(db, user, claim, data)
    return claim


def _require_editable(user: CurrentUser, claim: ExpenseClaim, lock_version: int | None = None) -> None:
    if not is_owner(user, claim):
        raise ExpenseError("not_found", status=404)
    if claim.status not in EDITABLE_STATUSES:
        raise ExpenseError("not_editable", status=409)
    if lock_version is not None and lock_version != claim.lock_version:
        raise ExpenseError("stale", status=409)


def update(db: Session, user: CurrentUser, claim: ExpenseClaim, data: ClaimInput, *, lock_version: int | None) -> ExpenseClaim:
    claim = _lock(db, claim)
    _require_editable(user, claim, lock_version)
    _apply(db, user, claim, data)
    return claim


def delete_draft(db: Session, user: CurrentUser, claim: ExpenseClaim) -> list[int]:
    """Nur nie eingereichte Entwürfe; gibt die Datei-IDs zurück (der Aufrufer löscht die Dateien nach dem Commit)."""
    claim = _lock(db, claim)
    if not is_owner(user, claim):
        raise ExpenseError("not_found", status=404)
    if claim.status != "draft" or request_of(db, claim) is not None:
        raise ExpenseError("not_deletable", status=409)
    file_ids = [row.stored_file_id for row, _ in files_of(db, claim)]
    db.delete(claim)
    db.flush()
    return file_ids


def file_count(db: Session, claim: ExpenseClaim) -> int:
    return int(db.scalar(select(func.count()).select_from(ExpenseClaimFile).where(ExpenseClaimFile.claim_id == claim.id)) or 0)


def line_by_public_id(db: Session, claim: ExpenseClaim, public_id: uuid.UUID | None) -> ExpenseClaimLine | None:
    if public_id is None:
        return None
    line = db.scalar(select(ExpenseClaimLine).where(ExpenseClaimLine.public_id == public_id, ExpenseClaimLine.claim_id == claim.id,
                                                    ExpenseClaimLine.tenant_id == claim.tenant_id))
    if line is None:
        raise ExpenseError("line_not_found", field="line_id")
    return line


def delete_file(db: Session, user: CurrentUser, claim: ExpenseClaim, file_public_id: uuid.UUID) -> int:
    claim = _lock(db, claim)
    _require_editable(user, claim)
    row = db.scalar(select(ExpenseClaimFile).where(ExpenseClaimFile.public_id == file_public_id, ExpenseClaimFile.claim_id == claim.id,
                                                   ExpenseClaimFile.tenant_id == claim.tenant_id))
    if row is None:
        raise ExpenseError("file_not_found", status=404)
    stored_file_id = row.stored_file_id
    db.delete(row)
    claim.updated_at = _now()
    claim.lock_version += 1
    db.flush()
    return stored_file_id


# ── Einreichen ───────────────────────────────────────────────────────────────────────────────


def subject_hash(db: Session, claim: ExpenseClaim) -> str:
    files = sorted(row.stored_file_id for row, _ in files_of(db, claim))
    return approval_service.subject_hash({
        "title": claim.title, "project": claim.project_id, "payee_iban": claim.payee_iban, "currency": claim.currency, "total": claim.total_rappen, "files": files,
        "lines": [[line.position, line.spent_on.isoformat(), line.description, int(line.amount_rappen)] for line in lines_of(db, claim)],
    })


def _check_one_fiscal_year(db: Session, claim: ExpenseClaim, lines: list[ExpenseClaimLine]) -> None:
    """Alle Positionen im selben Geschäftsjahr (Finanz-Review FU4, Befund 5): sonst fiele der Aufwand des alten Jahres
    mit dem spätesten Datum ins neue (Periodenabgrenzung). Je Jahr eine eigene Auslage."""
    from app.core.cycle_utils import get_cycle_year
    from app.services import fiscal_year_service

    reset = fiscal_year_service._reset_of(fiscal_year_service.primary_cycle(db, claim.tenant_id))
    if len({get_cycle_year(line.spent_on, *reset) for line in lines}) > 1:
        raise ExpenseError("line_dates_span_years", field="lines")


def _check_duplicate_receipts(db: Session, claim: ExpenseClaim, files: list[tuple[ExpenseClaimFile, StoredFile]]) -> None:
    """Derselbe Beleg (gleiche Prüfsumme) darf nicht zweimal erstattet werden (Finanz-Review FU4, Befund 2): nicht in
    einer anderen, nicht zurückgewiesenen bzw. zurückgezogenen Auslage und nicht als Beleg der Kasse."""
    sums = {stored.checksum_sha256 for _row, stored in files if stored.checksum_sha256}
    if not sums:
        return
    other_claims = db.scalar(
        select(func.count()).select_from(ExpenseClaimFile)
        .join(StoredFile, StoredFile.id == ExpenseClaimFile.stored_file_id)
        .join(ExpenseClaim, ExpenseClaim.id == ExpenseClaimFile.claim_id)
        .where(ExpenseClaimFile.tenant_id == claim.tenant_id, StoredFile.tenant_id == claim.tenant_id, ExpenseClaim.id != claim.id,
               ExpenseClaim.status.in_(("submitted", "changes_requested", "approved")), StoredFile.checksum_sha256.in_(sums))
    )
    in_finance = db.scalar(
        select(func.count()).select_from(FinanceReceipt).join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id)
        .where(FinanceReceipt.tenant_id == claim.tenant_id, StoredFile.tenant_id == claim.tenant_id, StoredFile.checksum_sha256.in_(sums))
    )
    if other_claims or in_finance:
        raise ExpenseError("receipt_duplicate", status=409, field="files")


def submit(db: Session, user: CurrentUser, claim: ExpenseClaim, *, lock_version: int | None) -> ApprovalRequest:
    """Einreichen bzw. nach einer Rückfrage neu einreichen. Jede Position braucht mindestens einen Beleg."""
    claim = _lock(db, claim)
    _require_editable(user, claim, lock_version)
    lines = lines_of(db, claim)
    if not lines:
        raise ExpenseError("no_lines", field="lines")
    files = files_of(db, claim)
    with_receipt = {row.line_id for row, stored in files if stored.scan_status != "infected"}
    missing = [line.position for line in lines if line.id not in with_receipt]
    if missing:
        raise ExpenseError("receipt_missing", field="files", params={"positions": missing})
    if any(stored.scan_status == "infected" for _, stored in files):
        raise ExpenseError("receipt_infected", field="files")
    if claim.total_rappen != sum(int(line.amount_rappen) for line in lines):
        raise ExpenseError("total_mismatch", status=409)  # nie: _apply hält die Summe nach
    _check_one_fiscal_year(db, claim, lines)
    _check_duplicate_receipts(db, claim, files)
    request = request_of(db, claim)
    if request is not None and request.status not in ("open", "changes_requested"):
        raise ExpenseError("not_editable", status=409)
    claim.status = "submitted"
    now = _now()
    claim.submitted_at = now
    claim.updated_at = now
    claim.lock_version += 1
    db.flush()
    digest = subject_hash(db, claim)
    if request is None:
        return approval_service.open_request(
            db, kind=KIND, tenant_id=claim.tenant_id, subject_id=claim.id, subject_hash_value=digest, title=claim.title,
            amount_rappen=int(claim.total_rappen), currency=claim.currency, requested_by=user.user_id,
        )
    return approval_service.resubmit(db, request, actor_user_id=user.user_id, subject_hash_value=digest, title=claim.title,
                                     amount_rappen=int(claim.total_rappen))


# ── Entscheiden ──────────────────────────────────────────────────────────────────────────────


def _expense_account(db: Session, claim: ExpenseClaim, public_id: uuid.UUID) -> LedgerAccount:
    from app.services import supplier_invoice_service as invoices

    try:
        return invoices._line_account(db, claim.tenant_id, claim.book_id, public_id)
    except invoices.SupplierInvoiceError as exc:
        raise ExpenseError("expense_account_invalid", field="lines") from exc


def set_accounts(
    db: Session, user: CurrentUser, claim: ExpenseClaim, accounts: dict[uuid.UUID, uuid.UUID], *, book_id: uuid.UUID | None = None,
) -> None:
    """Buch (optional) und Aufwandkonto je Position (nur wer entscheiden darf, nur solange eingereicht). Ändert Inhalt
    und Betrag nicht. Ein anderes Buch setzt alle Konten zurück (Konten gehören zum Buch)."""
    claim = _lock(db, claim)
    request = request_of(db, claim)
    if request is None or not approval_service.can_decide(user, request):
        raise ExpenseError("not_found", status=404)
    if claim.status != "submitted" or request.status != "open":
        raise ExpenseError("not_open", status=409)
    if book_id is not None:
        book = public_id_service.get_by_public_id(db, FinanceBook, book_id, tenant_id=claim.tenant_id)
        if book is None or book.is_archived:
            raise ExpenseError("book_not_found", field="book_id")
        if book.id != claim.book_id:
            claim.book_id = book.id
            claim.currency = book.currency or claim.currency
            for line in lines_of(db, claim):
                line.expense_account_id = None
    lines = {line.public_id: line for line in lines_of(db, claim)}
    for line_id, account_id in accounts.items():
        line = lines.get(line_id)
        if line is None:
            raise ExpenseError("line_not_found", field="lines")
        line.expense_account_id = _expense_account(db, claim, account_id).id
    claim.lock_version += 1
    claim.updated_at = _now()
    db.flush()


def _current_hash(db: Session, request: ApprovalRequest) -> str:
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.id == request.subject_id, ExpenseClaim.tenant_id == request.tenant_id)
                      .with_for_update())
    if claim is None:
        return ""
    return subject_hash(db, claim)


def _member_partner(db: Session, claim: ExpenseClaim) -> BusinessPartner:
    """Partner «Mitglied» der anfragenden Person mit Rolle Kreditor (angelegt bzw. ergänzt)."""
    from app.services import business_partner_service as partners

    if claim.requested_by is None:
        raise approval_service.ApprovalError("requester_missing", status=422)
    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == claim.tenant_id,
                                                      BusinessPartner.member_user_id == claim.requested_by).with_for_update())
    try:
        if partner is None:
            return partners.create(db, tenant_id=claim.tenant_id, kind="person", values={}, roles={"creditor"}, actor=None,
                                   member_user_id=claim.requested_by, source="manual")
        roles = set(partners.roles_of(db, [partner.id]).get(partner.id, []))
        if not roles & {"supplier", "creditor"}:
            partners.set_roles(db, partner, roles | {"creditor"}, actor=None)
    except partners.PartnerError as exc:
        raise approval_service.ApprovalError(f"partner_{exc.args[0] if exc.args else 'invalid'}", status=422) from exc
    return partner


def _book_invoice(db: Session, claim: ExpenseClaim, decider_id: int) -> SupplierInvoice:
    """Lieferantenrechnung an die Person anlegen, erfassen (bucht) und freigeben - mit der geprüften Logik der
    Lieferantenrechnungen. Fehler rollen den ganzen Entscheid zurück."""
    from app.services import supplier_invoice_service as invoices

    lines = lines_of(db, claim)
    if any(line.expense_account_id is None for line in lines):
        raise approval_service.ApprovalError("accounts_missing", status=422)
    partner = _member_partner(db, claim)
    project = None
    if claim.project_id is not None:
        from app.models.project_entities import Project

        row = db.get(Project, claim.project_id)
        project = row.public_id if row is not None else None
    accounts = {a.id: a.public_id for a in db.scalars(select(LedgerAccount).where(LedgerAccount.id.in_({l.expense_account_id for l in lines})))}
    spent = max(line.spent_on for line in lines)
    today = swiss_today()
    data = invoices.DraftInput(
        partner_public_id=partner.public_id, supplier_reference=f"Auslage {str(claim.public_id)[-12:]}",
        invoice_date=spent, due_date=max(today, spent), iban=claim.payee_iban, reference_type="NON",
        message=f"Auslage {claim.title}"[:140], note=None,
        lines=[{"description": f"{line.spent_on.strftime('%d.%m.%Y')} {line.description}"[:200], "amount_rappen": int(line.amount_rappen),
                "expense_account_id": accounts[line.expense_account_id], "vat_code": None, "project_id": project} for line in lines],
        can_see_private=True,
    )
    try:
        invoice = invoices.create_draft(db, tenant_id=claim.tenant_id, book_id=claim.book_id, actor_user_id=claim.requested_by, data=data)
        invoice = invoices.capture(db, invoice, actor_user_id=decider_id)
    except invoices.SupplierInvoiceError as exc:
        raise approval_service.ApprovalError(f"invoice_{exc.code}", status=422) from exc
    if invoice.total_rappen != claim.total_rappen:
        raise approval_service.ApprovalError("total_mismatch", status=409)  # Nullfehler-Regel: nie still abweichen
    if invoice.approved_at is None and decider_id in approval_service.holders(db, claim.tenant_id, P.FINANCES_MANAGE):
        # Vier-Augen am Buch: die Freigabe der Auslage durch eine andere Person (mit «Finanzen verwalten») als die
        # anfragende ist das zweite Augenpaar. Ohne dieses Recht bleibt die Rechnung «zur Freigabe» (Finanz-Review Befund 8).
        invoice.approved_at = _now()
        invoice.approved_by = decider_id
        db.flush()
        from app.events import emit

        emit(db, event_type="supplier_invoice.approved", tenant_id=invoice.tenant_id, resource_id=str(invoice.public_id),
             actor_user_id=decider_id)
    for row, _stored in files_of(db, claim):
        db.add(FinanceReceipt(tenant_id=claim.tenant_id, supplier_invoice_id=invoice.id, stored_file_id=row.stored_file_id,
                              created_by=claim.requested_by))
    db.flush()
    return invoice


def _check_decision(db: Session, request: ApprovalRequest, status: str, subject_version: int | None = None) -> None:
    """Vor dem Freigeben: Buch und Aufwandkonten sind die, die die entscheidende Person gesehen hat (``subject_version`` =
    ``lock_version`` der Auslage, Security-Review FU4 Fund 6), und jede Position hat ein Aufwandkonto."""
    if status != "approved":
        return
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.id == request.subject_id, ExpenseClaim.tenant_id == request.tenant_id))
    if claim is None:
        raise approval_service.ApprovalError("not_found", status=404)
    if subject_version is not None and subject_version != claim.lock_version:
        raise approval_service.ApprovalError("stale")
    missing = db.scalar(select(func.count()).select_from(ExpenseClaimLine).where(
        ExpenseClaimLine.claim_id == request.subject_id, ExpenseClaimLine.tenant_id == request.tenant_id,
        ExpenseClaimLine.expense_account_id.is_(None)))
    if missing:
        raise approval_service.ApprovalError("accounts_missing", status=422)


def _on_decided(db: Session, request: ApprovalRequest, status: str, actor: int | None) -> None:
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.id == request.subject_id, ExpenseClaim.tenant_id == request.tenant_id)
                      .with_for_update())
    if claim is None:
        raise approval_service.ApprovalError("not_found", status=404)
    now = _now()
    if status == "approved":
        invoice = _book_invoice(db, claim, int(actor))
        claim.status = "approved"
        claim.supplier_invoice_id = invoice.id
        claim.decided_at = now
    elif status == "rejected":
        claim.status = "rejected"
        claim.decided_at = now
    elif status in ("changes_requested", "withdrawn"):
        claim.status = status
    claim.updated_at = now
    claim.lock_version += 1
    db.flush()


def _subject_ref(db: Session, request: ApprovalRequest) -> str | None:
    claim = db.get(ExpenseClaim, request.subject_id)
    return str(claim.public_id) if claim is not None and claim.tenant_id == request.tenant_id else None


approval_service.register(approval_service.ApprovalKind(
    key=KIND, subject_type="expense_claim", decide_permission=P.EXPENSES_DECIDE, feature=F.FINANCE,
    step_up_action="finance.expense_approve", current_hash=_current_hash, on_decided=_on_decided, subject_ref=_subject_ref,
    check_decision=_check_decision,
))


# ── Auszahlen ────────────────────────────────────────────────────────────────────────────────


def _approved_invoice(db: Session, claim: ExpenseClaim) -> SupplierInvoice:
    if claim.status != "approved" or claim.supplier_invoice_id is None:
        raise ExpenseError("not_approved", status=409)
    invoice = db.get(SupplierInvoice, claim.supplier_invoice_id)
    if invoice is None or invoice.tenant_id != claim.tenant_id:
        raise ExpenseError("not_approved", status=409)
    return invoice


def pay(db: Session, user: CurrentUser, claim: ExpenseClaim, *, finance_account_id: uuid.UUID, paid_on: date) -> SupplierInvoice:
    """Bar bzw. von Hand ausbezahlt: Zahlung der Lieferantenrechnung über den ganzen offenen Betrag."""
    from app.services import supplier_invoice_service as invoices

    invoice = _approved_invoice(db, claim)
    if invoices.order_line_of(db, invoice.id) is not None:
        # schon im Zahlungsauftrag: sonst zahlte die Bank ein zweites Mal (Finanz-Review Befund 1)
        raise ExpenseError("in_payment_order", status=409)
    account = public_id_service.get_by_public_id(db, FinanceAccount, finance_account_id, tenant_id=claim.tenant_id)
    if account is None:
        raise ExpenseError("finance_account_not_found", field="finance_account_id")
    if paid_on > swiss_today():
        raise ExpenseError("paid_on_future", field="paid_on")
    try:
        invoices.add_payment(db, invoice, actor_user_id=user.user_id, amount_rappen=invoices.open_rappen(invoice), paid_on=paid_on,
                             finance_account=account, source="manual", note=f"Auslage {claim.title}"[:200])
    except invoices.SupplierInvoiceError as exc:
        raise ExpenseError(f"invoice_{exc.code}", status=422) from exc
    return invoice


def take_into_order(db: Session, user: CurrentUser, claim: ExpenseClaim, *, order_id: uuid.UUID) -> int:
    """Als Zeile in einen Zahlungsauftrag (Entwurf) desselben Buchs übernehmen; bezahlt ist sie erst über den
    Kontoauszug oder eine von Hand erfasste Zahlung. Gibt den Betrag der Zeile zurück."""
    from app.services import business_partner_service, payment_order_service
    from app.services import supplier_invoice_service as invoices

    invoice = _approved_invoice(db, claim)
    order = payment_order_service.get_order(db, claim.tenant_id, order_id)
    if order is None or order.book_id != claim.book_id:
        raise ExpenseError("order_not_found", status=404)
    try:
        lines = invoices.take_into_order(db, order, [invoice], can_see_private=business_partner_service.can_see_private(user))
    except invoices.SupplierInvoiceError as exc:
        raise ExpenseError(exc.code, status=422, params=getattr(exc, "params", None)) from exc
    return sum(int(line.amount_rappen) for line in lines)


def book_of(db: Session, claim: ExpenseClaim) -> FinanceBook | None:
    return db.get(FinanceBook, claim.book_id)


# ── Belege hochladen ─────────────────────────────────────────────────────────────────────────


@dataclass
class FileOutcome:
    created: list[ExpenseClaimFile]
    rejected: list[dict]


async def add_files(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread)
    db: Session, user: CurrentUser, claim: ExpenseClaim, line: ExpenseClaimLine | None, files: list[tuple[str, bytes]],
) -> FileOutcome:
    """Belege (PDF oder Bild) an eine Auslage bzw. Position hängen: gemeinsame Upload-Pipeline wie die Belege der Kasse
    (Grösse, Magic-Bytes, ClamAV, Kontingent). Nur die anfragende Person, nur im Entwurf bzw. nach einer Rückfrage.
    Committet."""
    import asyncio

    from fastapi import HTTPException

    from app import scanner
    from app.core.config import settings
    from app.services import finance_receipt_service as receipts
    from app.services.upload_lock import acquire_upload_lock
    from app.services.upload_pipeline import MAX_UPLOAD_BYTES, ingest_file, upload_failure

    prepared = [await asyncio.to_thread(receipts._prepare, name, content) for name, content in files]
    statuses = await scanner.scan_many([content for _name, content in prepared], host=settings.clamav_host, port=settings.clamav_port)
    await acquire_upload_lock(db, claim.tenant_id)
    locked = _lock(db, claim)
    _require_editable(user, locked)
    existing = file_count(db, locked)
    outcome = FileOutcome(created=[], rejected=[])
    for (name, content), scan_status in zip(prepared, statuses):
        if existing + len(outcome.created) >= MAX_FILES:
            outcome.rejected.append({"name": name, "status": "failed", "code": "too_many", "params": {"max": MAX_FILES}})
            continue
        try:
            result = ingest_file(
                db, tenant_id=locked.tenant_id, content=content, original_filename=name or "beleg", scan_status=scan_status,
                sniff=lambda data, filename=name: (
                    mime if (mime := receipts.receipt_mime(data, filename or "")) in receipts.RECEIPT_IMAGE_MIMES | {"application/pdf"} else None
                ),
                max_bytes=MAX_UPLOAD_BYTES, storage_subdir_parts=(f"tenant-{locked.tenant_id}", "expenses"),
                enable_perceptual_dedupe=False, enable_thumbnail=(receipts.receipt_mime(content, name or "") in receipts.RECEIPT_IMAGE_MIMES),
                created_by=user.user_id,
            )
        except HTTPException as exc:
            outcome.rejected.append(upload_failure(name or "beleg", exc))
            continue
        row = ExpenseClaimFile(tenant_id=locked.tenant_id, claim_id=locked.id, line_id=line.id if line else None,
                               stored_file_id=result.stored_file.id, created_by=user.user_id)
        db.add(row)
        db.flush()
        outcome.created.append(row)
    if outcome.created:
        locked.updated_at = _now()
        locked.lock_version += 1
    db.commit()
    return outcome
