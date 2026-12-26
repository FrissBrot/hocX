"""Überzahlung und Guthaben (1.19 Ü1-Ü5, Entscheide Nutzer 26.12.2026).

Zu viel bezahltes Geld (Bankabgleich, ``bank_statement_service._book_invoice_payment``) wird je Fall entschieden (Ü1 D):

* **Guthaben** (Vorschlag): Einnahme auf das Passivkonto «Vorauszahlungen/Guthaben» (``prepayments``) - kein Ertrag. Im
  Kassenbuch ist das Konto eine Kategorie ausserhalb von Ertrag und Aufwand (Ü5: offener Posten ausserhalb der Kasse-
  Erfolgsrechnung; das Geld liegt trotzdem auf dem Geldkonto, damit Kasse = Kontoauszug bleibt).
* **Rückzahlung** (Ü3): Guthaben wie oben, dazu eine Zeile im Zahlungsauftrag (pain.001) an die IBAN aus dem Kontoauszug;
  die spätere Belastung gleicht der Bankabgleich über die EndToEndId ab (``confirm_refund``), Buchung «Vorauszahlungen an
  Bank».
* **Einnahme behalten**: wie bis 1.18 eine Einnahme (Standard «Spenden»), auch automatisch unter der Schwelle des Buchs (Ü4).

Ein offenes Guthaben lässt sich mit einer offenen Rechnung desselben Zahlers verrechnen (Ü2, Vorschlag, die Kasse bestätigt):
eine Zahlung (``invoice_payment.source = 'credit_balance'``) auf dasselbe Geldkonto plus die Gegenbuchung «Vorauszahlungen»
(Geld bleibt netto unverändert). Ein Rest nach einer Teilverrechnung wird ein neues offenes Guthaben (``parent_id``).

Invariante (Prüflauf ``check_tenant``): je Buch Summe aller Buchungen auf «Vorauszahlungen» = Summe der offenen bzw. zur
Rückzahlung vorgesehenen Guthaben; jede Eingangs- und Auflösungsbuchung existiert und gehört zum Buch. Beträge in Rappen.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.swiss_date import swiss_today
from app.documents.locking import lock_row
from app.models.entities import (
    FinanceAccount,
    FinanceBook,
    FinanceCreditBalance,
    FinanceTransaction,
    Invoice,
    LedgerAccount,
    PaymentOrder,
    PaymentOrderLine,
)
from app.services import public_id_service

PREPAYMENTS_TEMPLATE_KEY = "prepayments"
_PREPAYMENT_NUMBERS = ("205", "206", "207", "208", "209", "2050", "2051", "2052")
OPEN_STATUSES = ("open", "refund_pending")
OVERPAYMENT_CHOICES = ("credit", "refund", "keep")
THRESHOLD_MAX_RAPPEN = 10_000


class CreditBalanceError(ValueError):
    """Fachlicher, kuratierter Fehler (Route 409/422); ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _decimal(rappen: int) -> Decimal:
    return Decimal(rappen) / Decimal(100)


def _rappen(amount) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


def ensure_prepayments_account(db: Session, book: FinanceBook) -> LedgerAccount:
    """Passivkonto «Vorauszahlungen/Guthaben» (Vorlagen-Schlüssel ``prepayments``): beim ersten Guthaben angelegt (Nummer 205
    bzw. die nächste freie, unter «Passiven», falls das Buch einen Kontenrahmen hat), danach wiederverwendet. Systemkonto."""
    from app.services import ledger_service

    existing = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == PREPAYMENTS_TEMPLATE_KEY)
    )
    if existing is not None:
        if existing.is_archived:
            existing.is_archived = False
        return existing
    used = set(db.scalars(
        select(LedgerAccount.number).where(
            LedgerAccount.book_id == book.id, LedgerAccount.number.is_not(None), LedgerAccount.is_archived.is_(False)
        )
    ))
    number = next((n for n in _PREPAYMENT_NUMBERS if n not in used), None)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "liability")
    ) or 0
    account = LedgerAccount(
        tenant_id=book.tenant_id, book_id=book.id, kind="liability", name=None, number=number,
        template_key=PREPAYMENTS_TEMPLATE_KEY, sort_index=int(max_sort) + 1, is_system=True,
        parent_id=ledger_service.template_group_id(db, book.id, "liability"),
    )
    db.add(account)
    db.flush()
    return account


def _tx(db: Session, *, account_id: int, book_id: int, rappen: int, category_id: int, when: date, description: str) -> FinanceTransaction:
    from app.services import fiscal_year_service

    if fiscal_year_service.closed_year_for(db, book_id, when) is not None:
        raise CreditBalanceError("Das Geschäftsjahr dieses Datums ist abgeschlossen.", code="fiscal_year_closed")
    tx = FinanceTransaction(
        account_id=account_id, book_id=book_id, amount=_decimal(rappen), description=description, transaction_date=when,
        category_id=category_id,
    )
    db.add(tx)
    db.flush()
    return tx


def resolve_choice(book: FinanceBook, remainder: int, choice: str | None) -> str:
    """Wahl für einen Überzahlungs-Rest: ausdrücklich gewählt, sonst unter/gleich der Schwelle des Buchs «Einnahme behalten»
    (Ü4, Schwelle 0 = aus), sonst der Vorschlag «Guthaben» (Ü1 D)."""
    if choice is not None:
        if choice not in OVERPAYMENT_CHOICES:
            raise CreditBalanceError("Unbekannte Wahl für die Überzahlung.", code="choice_invalid")
        return choice
    threshold = int(book.overpayment_threshold_rappen or 0)
    if threshold > 0 and remainder <= threshold:
        return "keep"
    return "credit"


def keep_category(db: Session, book_id: int, invoice: Invoice | None) -> int | None:
    """Ertragskonto für «Einnahme behalten»: «Spenden» des Buchs, sonst das Ertragskonto der ersten Rechnungsposition."""
    donations = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "donations",
                                                         LedgerAccount.is_archived.is_(False)))
    if donations is not None:
        return donations
    other = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "other_income",
                                                     LedgerAccount.is_archived.is_(False)))
    if other is not None:
        return other
    if invoice is not None:
        from app.services import invoice_service

        return next((ln.income_account_id for ln in invoice_service.lines_of(db, invoice.id) if ln.income_account_id is not None), None)
    return None


def create_from_overpayment(
    db: Session, *, invoice: Invoice, account: FinanceAccount, remainder: int, when: date, bank_line_id: int | None,
    refund_iban: str | None, actor_user_id: int | None,
) -> tuple[FinanceCreditBalance, FinanceTransaction]:
    """Guthaben aus einem Überzahlungs-Rest: Einnahme auf «Vorauszahlungen» des Buchs der Rechnung (Geldkonto ``account``)."""
    if remainder <= 0:
        raise CreditBalanceError("Kein Rest.", code="nothing_left")
    book = db.get(FinanceBook, invoice.book_id)
    prepayments = ensure_prepayments_account(db, book)
    tx = _tx(db, account_id=account.id, book_id=invoice.book_id, rappen=remainder, category_id=prepayments.id, when=when,
             description=f"Guthaben aus Rechnung {invoice.number}")
    credit = FinanceCreditBalance(
        tenant_id=invoice.tenant_id, book_id=invoice.book_id, partner_id=invoice.partner_id,
        recipient_user_id=invoice.recipient_user_id, source_invoice_id=invoice.id, source_bank_line_id=bank_line_id,
        amount_rappen=remainder, status="open", ledger_account_id=prepayments.id, money_account_id=account.id,
        finance_transaction_id=tx.id, refund_iban=(refund_iban or None), created_by=actor_user_id or None,
    )
    db.add(credit)
    db.flush()
    return credit, tx


def _credit(db: Session, tenant_id: int, public_id: uuid.UUID) -> FinanceCreditBalance:
    credit = public_id_service.get_by_public_id(db, FinanceCreditBalance, public_id, tenant_id=tenant_id)
    if credit is None:
        raise CreditBalanceError("Guthaben nicht gefunden.", code="not_found")
    return lock_row(db, credit)


def _require_open(credit: FinanceCreditBalance) -> None:
    if credit.status != "open":
        raise CreditBalanceError("Das Guthaben ist nicht mehr offen.", code="not_open")


def _resolve(credit: FinanceCreditBalance, status: str, tx_ids: list[int], actor_user_id: int | None) -> None:
    credit.status = status
    credit.resolve_transaction_ids = list(tx_ids)
    credit.resolved_at = _now()
    credit.resolved_by = actor_user_id or None


def keep_as_income(db: Session, credit: FinanceCreditBalance, *, actor_user_id: int, on: date | None = None,
                   note: str | None = None) -> FinanceCreditBalance:
    """Offenes Guthaben als Einnahme behalten (Spende): Umbuchung auf demselben Geldkonto «Vorauszahlungen» → Ertrag."""
    credit = lock_row(db, credit)
    _require_open(credit)
    when = on or swiss_today()
    category = keep_category(db, credit.book_id, db.get(Invoice, credit.source_invoice_id) if credit.source_invoice_id else None)
    if category is None:
        raise CreditBalanceError("Kein Ertragskonto für die Einnahme.", code="no_income_account")
    out = _tx(db, account_id=credit.money_account_id, book_id=credit.book_id, rappen=-int(credit.amount_rappen),
              category_id=credit.ledger_account_id, when=when, description="Guthaben als Einnahme behalten")
    into = _tx(db, account_id=credit.money_account_id, book_id=credit.book_id, rappen=int(credit.amount_rappen),
               category_id=category, when=when, description="Guthaben als Einnahme behalten")
    _resolve(credit, "kept", [out.id, into.id], actor_user_id)
    if note:
        credit.note = note[:1000]
    db.flush()
    return credit


def open_credits_for_invoice(db: Session, invoice: Invoice) -> list[FinanceCreditBalance]:
    """Offene Guthaben desselben Zahlers (Geschäftspartner bzw. Mitglied) im Buch der Rechnung - Vorschlag zur Verrechnung."""
    if invoice.partner_id is None and invoice.recipient_user_id is None:
        return []
    query = select(FinanceCreditBalance).where(
        FinanceCreditBalance.tenant_id == invoice.tenant_id, FinanceCreditBalance.book_id == invoice.book_id,
        FinanceCreditBalance.status == "open",
    )
    if invoice.partner_id is not None:
        query = query.where(FinanceCreditBalance.partner_id == invoice.partner_id)
    else:
        query = query.where(FinanceCreditBalance.recipient_user_id == invoice.recipient_user_id,
                            FinanceCreditBalance.partner_id.is_(None))
    return list(db.scalars(query.order_by(FinanceCreditBalance.id)))


def apply_to_invoice(db: Session, credit: FinanceCreditBalance, invoice: Invoice, *, actor_user_id: int,
                     on: date | None = None) -> FinanceCreditBalance | None:
    """Guthaben mit einer offenen Rechnung desselben Zahlers verrechnen (Ü2, bestätigt durch die Kasse). Betrag = kleiner von
    Guthaben und offenem Betrag (inkl. Gebühren, OR 85 wie eine Zahlung). Rückgabe: das Rest-Guthaben (oder None)."""
    from app.services import invoice_service

    credit = lock_row(db, credit)
    _require_open(credit)
    invoice = lock_row(db, invoice)
    if invoice.tenant_id != credit.tenant_id or invoice.book_id != credit.book_id:
        raise CreditBalanceError("Rechnung aus einem anderen Buch.", code="book_mismatch")
    if credit not in open_credits_for_invoice(db, invoice):
        raise CreditBalanceError("Das Guthaben gehört einem anderen Zahler.", code="payer_mismatch")
    if invoice.status not in ("issued", "partially_paid"):
        raise CreditBalanceError("Die Rechnung ist nicht offen.", code="invoice_not_open")
    open_amount = invoice_service.open_total_rappen(db, invoice)
    amount = min(int(credit.amount_rappen), open_amount)
    if amount <= 0:
        raise CreditBalanceError("Die Rechnung ist beglichen.", code="invoice_settled")
    when = on or swiss_today()
    money = db.get(FinanceAccount, credit.money_account_id)
    try:
        payment, _txs = invoice_service.add_payment(
            db, invoice, actor_user_id=actor_user_id, amount_rappen=amount, paid_on=when,
            finance_account_public_id=money.public_id, source="credit_balance", note="Verrechnung Guthaben",
        )
    except invoice_service.InvoiceError as exc:
        raise CreditBalanceError(str(exc), code=f"invoice_{exc.code}") from exc
    out = _tx(db, account_id=credit.money_account_id, book_id=credit.book_id, rappen=-amount, category_id=credit.ledger_account_id,
              when=when, description=f"Verrechnung Guthaben mit Rechnung {invoice.number}")
    _resolve(credit, "applied", [out.id], actor_user_id)
    credit.applied_invoice_id = invoice.id
    credit.applied_payment_id = payment.id
    db.flush()
    rest = int(credit.amount_rappen) - amount
    if rest <= 0:
        return None
    child = FinanceCreditBalance(
        tenant_id=credit.tenant_id, book_id=credit.book_id, partner_id=credit.partner_id, recipient_user_id=credit.recipient_user_id,
        source_invoice_id=credit.source_invoice_id, source_bank_line_id=credit.source_bank_line_id, parent_id=credit.id,
        amount_rappen=rest, status="open", ledger_account_id=credit.ledger_account_id, money_account_id=credit.money_account_id,
        refund_iban=credit.refund_iban, created_by=actor_user_id or None,
    )
    db.add(child)
    db.flush()
    return child


def refund_into_order(db: Session, credit: FinanceCreditBalance, order: PaymentOrder, *, actor_user_id: int) -> PaymentOrderLine:
    """Rückzahlung (Ü3): Zeile im Zahlungsauftrag (Entwurf, gleiches Buch) an die IBAN aus dem Kontoauszug, Empfänger aus der
    Rechnung. Das Guthaben ist danach «Rückzahlung vorgesehen»; die Belastung gleicht der Bankabgleich ab."""
    from app.services import payment_order_service, qr_bill

    credit = lock_row(db, credit)
    _require_open(credit)
    order = lock_row(db, order)  # gleichzeitiger Export: Zeile nie in einem schon heruntergeladenen Auftrag
    if order.tenant_id != credit.tenant_id or order.book_id != credit.book_id:
        raise CreditBalanceError("Zahlungsauftrag aus einem anderen Buch.", code="book_mismatch")
    if order.status != "draft":
        raise CreditBalanceError("Der Zahlungsauftrag ist schon heruntergeladen.", code="order_exported")
    from app.models.entities import BankStatementLine

    source_line = db.get(BankStatementLine, credit.source_bank_line_id) if credit.source_bank_line_id else None
    if source_line is not None and source_line.book_id != credit.book_id:
        # buchübergreifend eingegangen (Geld im anderen Buch): Rückzahlung wäre dort zu belasten - nicht unterstützt
        raise CreditBalanceError("Rückzahlung nur im Buch, in dem das Geld eingegangen ist.", code="cross_book")
    iban = (credit.refund_iban or "").replace(" ", "")
    if not iban:
        raise CreditBalanceError("Keine IBAN für die Rückzahlung bekannt.", code="no_iban")
    try:
        iban = qr_bill.normalize_iban(iban)
    except qr_bill.QrBillError as exc:
        raise CreditBalanceError("Die IBAN für die Rückzahlung ist ungültig.", code="bad_iban") from exc
    if qr_bill.is_qr_iban(iban):
        raise CreditBalanceError("An eine QR-IBAN ist keine Rückzahlung ohne Referenz möglich.", code="qr_iban")
    invoice = db.get(Invoice, credit.source_invoice_id) if credit.source_invoice_id else None
    snapshot = (invoice.recipient_snapshot if invoice is not None else None) or {}
    name = (snapshot.get("name") or "").strip()[:70]
    if not name or not (snapshot.get("postal_code") or "").strip() or not (snapshot.get("town") or "").strip():
        raise CreditBalanceError("Für die Rückzahlung fehlt die Adresse des Zahlers.", code="no_address")
    _, count = payment_order_service.order_totals(db, order)
    if count >= 500:
        raise CreditBalanceError("Ein Zahlungsauftrag fasst höchstens 500 Zeilen.", code="too_many_lines")
    next_pos = (db.scalar(select(func.coalesce(func.max(PaymentOrderLine.position), 0)).where(PaymentOrderLine.order_id == order.id)) or 0) + 1
    message = f"Rückzahlung Guthaben Rechnung {invoice.number}"[:140] if invoice is not None else "Rückzahlung Guthaben"
    line = PaymentOrderLine(
        tenant_id=order.tenant_id, order_id=order.id, position=next_pos, creditor_name=name,
        creditor_street=(snapshot.get("street") or None), creditor_building=(snapshot.get("building_number") or None),
        creditor_postal_code=snapshot["postal_code"].strip(), creditor_town=snapshot["town"].strip(),
        creditor_country=(snapshot.get("country") or "CH").upper(), creditor_iban=iban, amount_rappen=int(credit.amount_rappen),
        reference_type="NON", reference=None, message=message, credit_balance_id=credit.id,
    )
    db.add(line)
    db.flush()
    credit.status = "refund_pending"
    credit.payment_order_line_id = line.id
    db.flush()
    return line


def cancel_refund(db: Session, credit: FinanceCreditBalance, *, actor_user_id: int) -> FinanceCreditBalance:
    """Rückzahlung zurücknehmen, solange der Auftrag nicht heruntergeladen ist: Zeile entfernen, Guthaben wieder offen."""
    credit = lock_row(db, credit)
    if credit.status != "refund_pending":
        raise CreditBalanceError("Keine Rückzahlung vorgesehen.", code="not_refund_pending")
    line = db.get(PaymentOrderLine, credit.payment_order_line_id) if credit.payment_order_line_id else None
    if line is not None:
        order = db.get(PaymentOrder, line.order_id)
        if order is not None and order.status != "draft":
            raise CreditBalanceError("Der Zahlungsauftrag ist schon heruntergeladen.", code="order_exported")
        db.delete(line)
    credit.status = "open"
    credit.payment_order_line_id = None
    db.flush()
    return credit


def confirm_refund(db: Session, credit: FinanceCreditBalance, *, account: FinanceAccount, when: date, actor_user_id: int | None) -> FinanceTransaction:
    """Belastung der Rückzahlung (Bankabgleich): «Vorauszahlungen an Bank» auf dem Geldkonto der Zeile; Guthaben erledigt."""
    credit = lock_row(db, credit)
    if credit.status != "refund_pending":
        raise CreditBalanceError("Keine Rückzahlung vorgesehen.", code="not_refund_pending")
    if account.book_id != credit.book_id:
        raise CreditBalanceError("Geldkonto aus einem anderen Buch.", code="book_mismatch")
    tx = _tx(db, account_id=account.id, book_id=credit.book_id, rappen=-int(credit.amount_rappen), category_id=credit.ledger_account_id,
             when=when, description="Rückzahlung Guthaben")
    _resolve(credit, "refunded", [tx.id], actor_user_id)
    db.flush()
    return tx


def void_for_undo(db: Session, credit: FinanceCreditBalance) -> None:
    """Rückgängig der Zeile, aus der das Guthaben stammt: nur solange es offen ist (die Eingangsbuchung storniert der
    Bankabgleich mit allen anderen Buchungen der Zeile)."""
    credit = lock_row(db, credit)
    if credit.status != "open":
        raise CreditBalanceError("Das Guthaben ist schon verwendet; zuerst die Verwendung zurücknehmen.", code="credit_used")
    credit.status = "voided"
    credit.resolved_at = _now()
    db.flush()


# --- Prüflauf (Qualitätsregel Finanzen 8) ---------------------------------------------------------------------------

def check_tenant(db: Session, tenant_id: int) -> int:
    """Abweichungen der Guthaben eines Mandanten (Soll 0): je Buch Summe der Buchungen auf «Vorauszahlungen» = Summe offener
    bzw. zur Rückzahlung vorgesehener Guthaben; Eingangsbuchung = Betrag (ausser Rest nach Teilverrechnung); Auflösung
    (verrechnet/behalten/zurückbezahlt) = −(Betrag − Rest) auf «Vorauszahlungen»; verworfen nur mit stornierter Eingang."""
    failures = 0
    credits = list(db.scalars(select(FinanceCreditBalance).where(FinanceCreditBalance.tenant_id == tenant_id)))
    by_parent = {c.parent_id: c for c in credits if c.parent_id is not None}
    expected: dict[int, int] = {}
    accounts: dict[int, int] = {}
    for credit in credits:
        accounts[credit.book_id] = credit.ledger_account_id
        if credit.status in OPEN_STATUSES:
            expected[credit.book_id] = expected.get(credit.book_id, 0) + int(credit.amount_rappen)
        if credit.parent_id is None:
            tx = db.get(FinanceTransaction, credit.finance_transaction_id) if credit.finance_transaction_id else None
            if (tx is None or tx.book_id != credit.book_id or tx.category_id != credit.ledger_account_id
                    or _rappen(tx.amount) != int(credit.amount_rappen)) and credit.status != "voided":
                failures += 1
                continue
        if credit.status in ("applied", "kept", "refunded"):
            ids = list(credit.resolve_transaction_ids or [])
            txs = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(ids or [0]))))
            child = by_parent.get(credit.id)
            used = int(credit.amount_rappen) - (int(child.amount_rappen) if child is not None else 0)
            prepay = sum(_rappen(t.amount) for t in txs if t.category_id == credit.ledger_account_id)
            if len(txs) != len(ids) or any(t.book_id != credit.book_id for t in txs) or prepay != -used:
                failures += 1
            if credit.status == "applied" and credit.applied_payment_id is None:
                failures += 1
    for book_id, account_id in accounts.items():
        booked = int(db.scalar(
            select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
            .where(FinanceTransaction.book_id == book_id, FinanceTransaction.category_id == account_id)
        ) or 0)
        if booked != expected.get(book_id, 0):
            failures += 1
    return failures
