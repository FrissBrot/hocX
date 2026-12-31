"""Bankabgleich: Import, Abgleich, Bestätigen, Vollautomatik, Rückgängig (F6, 1.18), buch-fähig.

Baut auf dem camt-Parser (``services/bank_import/camt.py``), dem Abgleich (``services/bank_match.py``)
und der Rechnungs-Zahlungslogik (F4, ``services/invoice_service.py``) auf. Rappen-Integer überall;
die Rohdatei wird nie gespeichert (nur ``file_sha256``). Jede Abfrage ist auf ``tenant_id``/``book_id``
gescoped (Mandantentrennung). Vollautomatik bucht **nur** ``exact`` und nie buchübergreifend.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from types import SimpleNamespace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.documents.locking import lock_row
from app.models.entities import (
    BankStatementImport,
    BankStatementLine,
    FinanceAccount,
    FinanceBook,
    FinanceTransaction,
    Invoice,
    InvoicePayment,
)
from app.services import bank_match, fiscal_year_service, invoice_service, public_id_service
from app.services.audit_service import AuditService
from app.services.bank_import import camt
from app.services.event_service import swiss_today

audit = AuditService()


class BankStatementError(ValueError):
    """Fachlicher, kuratierter Fehler (Route: 409/422). ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str, params: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.params = params or {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rappen_to_decimal(rappen: int) -> Decimal:
    """Rappen-Integer -> CHF-Decimal (nie float; Rappen-Disziplin, finance-zero-error)."""
    return Decimal(rappen) / Decimal(100)


# ── Import ────────────────────────────────────────────────────────────────────────────────────


def _bank_ref(line: dict, account_id: int) -> str:
    """Stabile Zeilen-Kennung: AcctSvcrRef, sonst ein Hash aus Datum/Betrag/Referenz/Text/Gegenpartei.
    Zusammen mit ``finance_account_id`` eindeutig (UNIQUE) - verhindert Doppelzeilen überlappender
    Auszüge."""
    svcr = (line.get("acct_svcr_ref") or "").strip()
    if svcr:
        return svcr[:140]
    parts = [
        str(account_id),
        line.get("booking_date") or line.get("value_date") or "",
        str(line.get("amount_rappen") or 0),
        (line.get("reference") or ""),
        (line.get("remittance") or "")[:60],
        (line.get("counterparty_iban") or line.get("counterparty_name") or "")[:60],
        line.get("end_to_end_id") or "",
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return f"h:{digest[:48]}"


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def import_statement(
    db: Session,
    *,
    tenant_id: int,
    finance_account: FinanceAccount,
    actor_user_id: int,
    data: bytes,
    has_invoicing: bool,
) -> BankStatementImport:
    """Importiert eine camt-Datei für ein Geldkonto: Doppelimport-Prüfung (Hash), Parsen im
    Kindprozess, Zeilen anlegen (überlappende überspringen), Abgleich und - bei ``bank_match_mode='auto'``
    - Vollautomatik der ``exact``-Zeilen. ``data`` wird nie gespeichert."""
    sha = camt.file_sha256(data)
    _reject_duplicate_file(db, tenant_id, sha)
    statement = camt.parse_camt(data)
    return import_parsed(
        db, tenant_id=tenant_id, finance_account=finance_account, actor_user_id=actor_user_id, sha=sha,
        fmt=statement.format, message_id=statement.message_id, period_from=statement.period_from,
        period_to=statement.period_to, lines=statement.lines, has_invoicing=has_invoicing,
    )


def _account_currency(db: Session, account: FinanceAccount) -> str:
    """ISO-Währung der Zeilen: Kontowährung, wenn sie ein ISO-Code ist, sonst die des Buchs."""
    label = (account.currency_label or "").strip().upper()
    if re.fullmatch(r"[A-Z]{3}", label):
        return label
    book = db.get(FinanceBook, account.book_id)
    return (book.currency if book is not None else "CHF")[:3]


def _reject_duplicate_file(db: Session, tenant_id: int, sha: str) -> None:
    existing = db.scalar(
        select(BankStatementImport).where(
            BankStatementImport.tenant_id == tenant_id, BankStatementImport.file_sha256 == sha
        )
    )
    if existing is not None:
        raise BankStatementError("Dieser Kontoauszug wurde bereits importiert.", code="duplicate_import")


def import_csv(
    db: Session, *, tenant_id: int, finance_account: FinanceAccount, actor_user_id: int, data: bytes,
    statement, has_invoicing: bool, auto_book: bool = True,
) -> BankStatementImport:
    """CSV-/Excel-Kontoauszug (1.19 C4) nach Spaltenzuordnung (``bank_import.csv_statement``): derselbe Weg wie camt
    (Doppelimport über den Datei-Hash, überlappende Zeilen über die Zeilen-Kennung, Abgleich, Vollautomatik)."""
    from app.services.bank_import import csv_statement

    sha = camt.file_sha256(data)
    _reject_duplicate_file(db, tenant_id, sha)
    csv_statement.require_complete(statement)
    lines = csv_statement.to_lines(statement, _account_currency(db, finance_account))
    dates = sorted(line["booking_date"] for line in lines if line.get("booking_date"))
    return import_parsed(
        db, tenant_id=tenant_id, finance_account=finance_account, actor_user_id=actor_user_id, sha=sha, fmt="csv",
        message_id=None, period_from=dates[0] if dates else None, period_to=dates[-1] if dates else None, lines=lines,
        has_invoicing=has_invoicing, auto_book=auto_book,
    )


def similar_line_count(db: Session, finance_account_id: int, lines: list[dict]) -> int:
    """Zeilen, zu denen es auf dem Konto schon eine Zeile mit gleichem Datum und Betrag gibt, aber mit anderer Kennung
    (z. B. aus einem camt-Auszug oder vor einer Zuordnungsänderung): mögliche Doppelte, die Kasse bestätigt."""
    refs = {_bank_ref(line, finance_account_id) for line in lines}
    dates = sorted(_parse_date(line.get("booking_date")) for line in lines if _parse_date(line.get("booking_date")))
    if not dates:
        return 0
    existing: dict[tuple, int] = {}
    for booking_date, amount in db.execute(select(BankStatementLine.booking_date, BankStatementLine.amount_rappen).where(
        BankStatementLine.finance_account_id == finance_account_id, BankStatementLine.bank_ref.not_in(refs) if refs else True,
        BankStatementLine.booking_date.between(dates[0], dates[-1]),
    )):
        key = (booking_date.isoformat() if booking_date else "", int(amount))
        existing[key] = existing.get(key, 0) + 1
    count = 0
    for line in lines:
        key = (line.get("booking_date") or "", int(line.get("amount_rappen") or 0))
        if existing.get(key, 0) > 0:
            existing[key] -= 1
            count += 1
    return count


def partial_group_count(db: Session, finance_account_id: int, lines: list[dict]) -> int:
    """Gruppen gleicher Buchungen (Datum, Betrag, Saldo), die nur teilweise schon eingelesen sind: welche der gleichen
    Zeilen neu ist, lässt sich nicht sicher sagen (Referenz/Zahler könnten vertauscht sein) - die Kasse prüft."""
    groups: dict[str, list[str]] = {}
    for line in lines:
        groups.setdefault(line.get("_group") or "", []).append(_bank_ref(line, finance_account_id))
    multi = {key: refs for key, refs in groups.items() if len(refs) > 1}
    if not multi:
        return 0
    known = set(db.scalars(select(BankStatementLine.bank_ref).where(
        BankStatementLine.finance_account_id == finance_account_id,
        BankStatementLine.bank_ref.in_([r for refs in multi.values() for r in refs]))))
    return sum(1 for refs in multi.values() if 0 < len(known & set(refs)) < len(refs))


def known_line_count(db: Session, finance_account_id: int, lines: list[dict]) -> int:
    """Wie viele dieser Zeilen schon importiert sind (überlappender Auszug, werden übersprungen)."""
    refs = {_bank_ref(line, finance_account_id) for line in lines}
    if not refs:
        return 0
    return int(db.scalar(select(func.count()).select_from(BankStatementLine).where(
        BankStatementLine.finance_account_id == finance_account_id, BankStatementLine.bank_ref.in_(refs))) or 0)


def import_parsed(
    db: Session, *, tenant_id: int, finance_account: FinanceAccount, actor_user_id: int, sha: str, fmt: str,
    message_id: str | None, period_from: str | None, period_to: str | None, lines: list[dict], has_invoicing: bool,
    auto_book: bool = True,
) -> BankStatementImport:
    """Geparste Zeilen (camt oder CSV) anlegen, abgleichen und bei Vollautomatik sichere Treffer buchen."""
    statement = SimpleNamespace(format=fmt, message_id=message_id, period_from=period_from, period_to=period_to, lines=lines)

    record = BankStatementImport(
        tenant_id=tenant_id,
        book_id=finance_account.book_id,
        finance_account_id=finance_account.id,
        format=statement.format,
        file_sha256=sha,
        message_id=(statement.message_id or None),
        period_from=_parse_date(statement.period_from),
        period_to=_parse_date(statement.period_to),
        line_count=0,
        status="parsed",
        imported_by=actor_user_id,
    )
    db.add(record)
    db.flush()

    existing_refs = set(
        db.scalars(
            select(BankStatementLine.bank_ref).where(BankStatementLine.finance_account_id == finance_account.id)
        )
    )
    created = 0
    for raw in statement.lines:
        bank_ref = _bank_ref(raw, finance_account.id)
        if bank_ref in existing_refs:
            continue  # überlappender Auszug: Zeile schon da
        existing_refs.add(bank_ref)
        line = BankStatementLine(
            tenant_id=tenant_id,
            book_id=finance_account.book_id,
            import_id=record.id,
            finance_account_id=finance_account.id,
            bank_ref=bank_ref,
            booking_date=_parse_date(raw.get("booking_date")),
            value_date=_parse_date(raw.get("value_date")),
            amount_rappen=int(raw.get("amount_rappen") or 0),
            currency=(raw.get("currency") or "CHF")[:3],
            reference=(raw.get("reference") or None),
            remittance=((raw.get("remittance") or "")[:140] or None),
            counterparty_name=(raw.get("counterparty_name") or None),
            counterparty_iban=(raw.get("counterparty_iban") or None),
            end_to_end_id=((raw.get("end_to_end_id") or "")[:35] or None),
            status="new",
        )
        db.add(line)
        created += 1
    record.line_count = created
    db.flush()

    rematch_import(db, record, has_invoicing=has_invoicing)

    book = db.get(FinanceBook, finance_account.book_id)
    if auto_book and book is not None and book.bank_match_mode == "auto":
        auto_book_exact(db, record, actor_user_id=actor_user_id)

    audit.log(
        db, action="finance.bank_statement_imported", tenant_id=tenant_id, actor_user_id=actor_user_id,
        entity_type="bank_statement_import", entity_id=record.id,
        details={"format": statement.format, "lines": created, "account_id": finance_account.id}, commit=False,
    )
    db.flush()
    return record


def rematch_import(db: Session, record: BankStatementImport, *, has_invoicing: bool) -> None:
    """Berechnet die Abgleichsvorschläge aller noch offenen Zeilen (status new/suggested) neu."""
    lines = db.scalars(
        select(BankStatementLine).where(
            BankStatementLine.import_id == record.id, BankStatementLine.status.in_(("new", "suggested"))
        )
    )
    any_suggested = False
    for line in lines:
        suggestion = bank_match.match_line(db, line, has_invoicing=has_invoicing)
        line.suggestion = suggestion
        line.status = "suggested"
        any_suggested = True
    if any_suggested and record.status == "parsed":
        record.status = "matched"
    db.flush()


# ── Buchen einer Zeile ─────────────────────────────────────────────────────────────────────────


def _open_rappen(db: Session, invoice: Invoice) -> int:
    """Offener Betrag inkl. offener Mahngebühren (1.19 M2, ``invoice_service.open_total_rappen``)."""
    return invoice_service.open_total_rappen(db, invoice)


def _money_account_of_book(db: Session, tenant_id: int, book_id: int, *, currency: str | None = None) -> FinanceAccount | None:
    """Erstes Geldkonto des Buchs; mit ``currency`` bevorzugt eines in dieser Währung (1.19 C2: der automatische
    Innentransfer braucht dieselbe Währung wie das Bankkonto der Zeile)."""
    query = select(FinanceAccount).where(FinanceAccount.tenant_id == tenant_id, FinanceAccount.book_id == book_id)
    if currency:
        found = db.scalar(query.where(FinanceAccount.currency_label == currency).order_by(FinanceAccount.id).limit(1))
        if found is not None:
            return found
    return db.scalar(query.order_by(FinanceAccount.id).limit(1))


def _mark_booked(line: BankStatementLine, *, auto: bool, actor_user_id: int | None) -> None:
    line.status = "booked"
    line.auto = auto
    line.decided_by = actor_user_id
    line.decided_at = _now()
    line.undone_at = None
    line.undone_by = None


def _book_invoice_payment(
    db: Session, line: BankStatementLine, invoice: Invoice, *, auto: bool, actor_user_id: int | None,
    overpayment: str | None = None, refund_order_public_id: uuid.UUID | None = None,
) -> None:
    """Bucht die Zahlung einer Zeile auf eine Rechnung (F4-Logik). Überzahlung: offener Betrag als
    Zahlung, Rest als einfache Buchung auf das Ertragskonto der ersten Position. Buchübergreifend
    (Rechnung in Buch B, Geld auf dem Bankkonto von Buch A, 1.19 C2): Zahlung (und Überzahlungs-Rest) im Buch der
    Rechnung auf dessen Geldkonto, danach automatisch ein **Innentransfer** B -> A über den ganzen Zeilenbetrag
    (``finance_transfer_service.book_transfer``, zwei verknüpfte Beine, ``transfer_group``). So stimmt das Bankkonto in A
    mit dem Auszug überein, das Geldkonto in B bleibt netto unverändert, und die Konsolidierung eliminiert den Transfer.
    Die Prüfungen des Transfers (Jahr gesperrt, Währung, archiviert) laufen vor der Zahlung; alles steht in einer
    Transaktion (die Routen rollen bei einem Fehler zurück)."""
    if line.amount_rappen <= 0:
        raise BankStatementError("Nur Gutschriften lassen sich einer Rechnung zuordnen.", code="not_a_credit")
    if invoice.status not in ("issued", "partially_paid"):
        raise BankStatementError("Die Rechnung ist nicht offen.", code="invoice_not_open")
    # Fremdwährung wird nie 1:1 gegen eine Rechnung gebucht (Release 1.18: nur CHF).
    if line.currency != invoice.currency:
        raise BankStatementError("Währung der Zahlung passt nicht zur Rechnung.", code="currency_mismatch")

    open_rappen = _open_rappen(db, invoice)
    if open_rappen <= 0:
        raise BankStatementError("Die Rechnung ist bereits beglichen.", code="invoice_settled")
    pay_amount = min(line.amount_rappen, open_rappen)

    cross_book = invoice.book_id != line.book_id
    paid_on = line.value_date or line.booking_date or swiss_today()
    if cross_book:
        account = _money_account_of_book(db, invoice.tenant_id, invoice.book_id, currency=line.currency)
        if account is None:
            raise BankStatementError(
                "Das Buch der Rechnung hat kein Geldkonto, auf das die Zahlung gebucht werden könnte.",
                code="cross_book_no_account",
            )
        note = f"Bankabgleich buchübergreifend: Geld auf Konto des Buchs {line.book_id}, Zahlung im Buch der Rechnung."
        # Innentransfer VOR der Zahlung prüfen (Jahr, Währung, Archiv): scheitert er, wird gar nichts gebucht
        _check_cross_book_transfer(db, line, from_account=account, on=paid_on)
    else:
        account = db.get(FinanceAccount, line.finance_account_id)
        if account is None:
            raise BankStatementError("Geldkonto nicht gefunden.", code="finance_account_not_found")
        note = None

    payment, payment_tx_ids = invoice_service.add_payment(
        db, invoice, actor_user_id=actor_user_id or 0, amount_rappen=pay_amount, paid_on=paid_on,
        finance_account_public_id=account.public_id, source="bank", auto=auto, note=note,
    )
    line.invoice_payment_id = payment.id
    line.finance_transaction_id = payment.finance_transaction_id

    # Die in DIESEM Vorgang erzeugten Buchungen exakt erfassen (Zahlung inkl. Kassenbuch-Splits und
    # Überzahlungs-Rest), nie über einen ID-Bereich: eine gleichzeitige Zahlung auf demselben Geldkonto,
    # die zwischen zwei Abfragen committet, darf nicht fälschlich als «eigene» Buchung eingesammelt werden
    # (sonst würde «Rückgängig» fremde Buchungen stornieren - Race B1/M3). «Rückgängig» storniert genau
    # diese Menge.
    booked = list(payment_tx_ids)
    remainder = line.amount_rappen - pay_amount
    if remainder > 0:
        # 1.19 Ü1/Ü4: je Fall Guthaben (Vorschlag), Rückzahlung oder Einnahme behalten; unter der Schwelle des Buchs Einnahme
        from app.services import credit_balance_service as cbs

        book = db.get(FinanceBook, invoice.book_id)
        try:
            choice = cbs.resolve_choice(book, remainder, overpayment)
        except cbs.CreditBalanceError as exc:
            raise BankStatementError(str(exc), code=exc.code) from exc
        if choice == "keep" and cbs.keep_category(db, invoice.book_id, invoice) is None:
            choice = "credit"  # kein Ertragskonto: nie eine Einnahme ohne Kategorie, sondern Guthaben (Prüf-Agent Ü 8)
        if choice == "refund" and cross_book:
            raise BankStatementError("Rückzahlung nur ohne buchübergreifende Zuordnung; als Guthaben übernehmen.",
                                     code="refund_cross_book")
        if choice == "keep":
            rest_tx = _book_overpayment_remainder(db, line, invoice, remainder, account=account, actor_user_id=actor_user_id)
        else:
            credit, rest_tx = cbs.create_from_overpayment(
                db, invoice=invoice, account=account, remainder=remainder, when=paid_on, bank_line_id=line.id,
                refund_iban=line.counterparty_iban, actor_user_id=actor_user_id,
            )
            if choice == "refund":
                order = _refund_order(db, line, invoice, refund_order_public_id)
                try:
                    cbs.refund_into_order(db, credit, order, actor_user_id=actor_user_id or 0)
                except cbs.CreditBalanceError as exc:
                    raise BankStatementError(str(exc), code=f"refund_{exc.code}") from exc
            audit.log(db, action="finance_credit.created", tenant_id=line.tenant_id, actor_user_id=actor_user_id,
                      entity_type="finance_credit_balance", entity_id=credit.id,
                      details={"amount_rappen": remainder, "choice": choice, "bank_line_id": line.id}, commit=False)
        booked.append(rest_tx.id)
    if cross_book:
        booked.extend(_book_cross_book_transfer(db, line, invoice, from_account=account, on=paid_on, actor_user_id=actor_user_id))
    db.flush()
    line.booked_transaction_ids = sorted(dict.fromkeys(booked))
    _mark_booked(line, auto=auto, actor_user_id=actor_user_id)
    db.flush()


def _book_credit_refund(db: Session, line: BankStatementLine, suggestion: dict, *, actor_user_id: int | None) -> None:
    """Belastung einer Rückzahlung (1.19 Ü3): «Vorauszahlungen an Bank» auf dem Geldkonto der Zeile, Guthaben erledigt."""
    from app.models.entities import FinanceCreditBalance
    from app.services import credit_balance_service as cbs

    pub = suggestion.get("credit_balance_public_id")
    credit = public_id_service.get_by_public_id(db, FinanceCreditBalance, uuid.UUID(pub), tenant_id=line.tenant_id) if pub else None
    if credit is None or -int(line.amount_rappen) != int(credit.amount_rappen):
        raise BankStatementError("Die Rückzahlung passt nicht mehr.", code="refund_mismatch")
    account = db.get(FinanceAccount, line.finance_account_id)
    try:
        tx = cbs.confirm_refund(db, credit, account=account, when=line.value_date or line.booking_date or swiss_today(),
                                actor_user_id=actor_user_id)
    except cbs.CreditBalanceError as exc:
        raise BankStatementError(str(exc), code=f"refund_{exc.code}") from exc
    line.finance_transaction_id = tx.id
    line.booked_transaction_ids = [tx.id]
    _mark_booked(line, auto=False, actor_user_id=actor_user_id)
    audit.log(db, action="finance_credit.refunded", tenant_id=line.tenant_id, actor_user_id=actor_user_id,
              entity_type="finance_credit_balance", entity_id=credit.id,
              details={"amount_rappen": int(credit.amount_rappen), "bank_line_id": line.id}, commit=False)
    db.flush()


def _refund_order(db: Session, line: BankStatementLine, invoice: Invoice, public_id: uuid.UUID | None):
    """Zahlungsauftrag (Entwurf, Buch der Rechnung) für eine Rückzahlung: der gewählte, sonst Fehler (die Kasse wählt)."""
    from app.models.entities import PaymentOrder

    order = public_id_service.get_by_public_id(db, PaymentOrder, public_id, tenant_id=line.tenant_id) if public_id else None
    if order is None or order.book_id != invoice.book_id or order.status != "draft":
        raise BankStatementError("Für die Rückzahlung einen Zahlungsauftrag (Entwurf) wählen.", code="refund_order_required")
    return order


def _book_overpayment_remainder(
    db: Session, line: BankStatementLine, invoice: Invoice, remainder: int, *, account: FinanceAccount,
    actor_user_id: int | None,
) -> FinanceTransaction:
    """Überzahlungs-Rest als einfache Einnahme auf das Geldkonto der Zahlung (``account``: das der Zeile bzw.
    buchübergreifend das Geldkonto im Buch der Rechnung), Ertragskonto der ersten Rechnungsposition (gehört zum Buch
    der Rechnung - darum nie ins Buch der Zeile, 1.19 C2). Hält den Kassenstand korrekt; eine spätere Rückzahlung ist
    ein eigener Schritt. Gibt die erzeugte Buchung zurück, damit der Aufrufer ihre ID exakt erfasst."""
    from app.services import credit_balance_service

    category_id = credit_balance_service.keep_category(db, invoice.book_id, invoice)
    tx = FinanceTransaction(
        account_id=account.id,
        book_id=account.book_id,
        amount=_rappen_to_decimal(remainder),
        description=f"Überzahlung Rechnung {invoice.number}",
        transaction_date=line.value_date or line.booking_date or swiss_today(),
        category_id=category_id,
    )
    db.add(tx)
    db.flush()
    return tx


def _cross_book_target(db: Session, line: BankStatementLine) -> FinanceAccount:
    to_account = db.get(FinanceAccount, line.finance_account_id)
    if to_account is None or to_account.tenant_id != line.tenant_id or to_account.book_id != line.book_id:
        raise BankStatementError("Geldkonto nicht gefunden.", code="finance_account_not_found")
    return to_account


def _check_cross_book_transfer(db: Session, line: BankStatementLine, *, from_account: FinanceAccount, on: date) -> None:
    from app.services import finance_transfer_service

    try:
        finance_transfer_service.check_transfer(
            db, from_account=from_account, to_account=_cross_book_target(db, line), amount_rappen=line.amount_rappen,
            on=on, description="Innentransfer",
        )
    except finance_transfer_service.TransferError as exc:
        raise BankStatementError(str(exc), code=f"cross_book_{exc.code}") from exc


def _book_cross_book_transfer(
    db: Session, line: BankStatementLine, invoice: Invoice, *, from_account: FinanceAccount, on: date,
    actor_user_id: int | None,
) -> list[int]:
    """Automatischer Innentransfer des buchübergreifenden Zahlungseingangs: ganzer Zeilenbetrag vom Geldkonto im Buch
    der Rechnung auf das Bankkonto der Zeile. Gibt die IDs beider Beine zurück (für «Rückgängig»)."""
    from app.services import finance_transfer_service

    to_account = _cross_book_target(db, line)
    try:
        result = finance_transfer_service.book_transfer(
            db, from_account=from_account, to_account=to_account, amount_rappen=line.amount_rappen, on=on,
            description=f"Innentransfer Zahlung Rechnung {invoice.number}",
        )
    except finance_transfer_service.TransferError as exc:
        raise BankStatementError(str(exc), code=f"cross_book_{exc.code}") from exc
    audit.log(
        db, action="finance.transfer_created", tenant_id=line.tenant_id, actor_user_id=actor_user_id,
        entity_type="bank_statement_line", entity_id=line.id,
        details={"transfer_group": str(result.transfer_group), "amount_rappen": line.amount_rappen, "source": "bank",
                 "from_book_id": from_account.book_id, "to_book_id": to_account.book_id}, commit=False,
    )
    return [result.out_tx.id, result.in_tx.id]


def _discount_date(db: Session, line: BankStatementLine, invoice) -> date | None:
    """Datum des Skontos einer Bankzahlung: Valuta; liegt sie in einer abgerechneten MWST-Periode («MWST abgerechnet
    bis», 2230), der erste Tag danach (Entgeltsminderung in der laufenden Abrechnung). None = noch nicht buchbar (der Tag
    danach liegt in der Zukunft)."""
    from app.services import fiscal_year_service

    on = line.value_date or line.booking_date or swiss_today()
    # wie supplier_invoice_service.add_reduction (2260): gesperrt bis (Jahresabschluss, «MWST abgerechnet bis») und
    # nie vor dem MWST-Datum der Rechnung; ohne Geschäftsjahre anzulegen
    until = fiscal_year_service.locked_until(db, invoice.book_id)
    if until is not None and on <= until:
        on = until + timedelta(days=1)
    if getattr(invoice, "vat_date", None) is not None and on < invoice.vat_date:
        on = invoice.vat_date
    return on if on <= swiss_today() else None


def _book_supplier_payment(
    db: Session, line: BankStatementLine, invoice, *, auto: bool, actor_user_id: int | None, discount_rappen: int = 0,
) -> None:
    """Bucht eine Belastung als Zahlung einer Lieferantenrechnung (1.19 GP6), nur im Buch des Geldkontos. Der Betrag
    darf den offenen Betrag nicht übersteigen (eine höhere Belastung wird von Hand geklärt)."""
    from app.services import supplier_invoice_service

    if line.amount_rappen >= 0:
        raise BankStatementError("Nur Belastungen lassen sich einer Lieferantenrechnung zuordnen.", code="not_a_debit")
    if line.currency != invoice.currency:
        raise BankStatementError("Währung der Zahlung passt nicht zur Rechnung.", code="currency_mismatch")
    if invoice.book_id != line.book_id:
        raise BankStatementError("Die Lieferantenrechnung gehört zu einem anderen Buch.", code="supplier_other_book")
    account = db.get(FinanceAccount, line.finance_account_id)
    if account is None:
        raise BankStatementError("Geldkonto nicht gefunden.", code="finance_account_not_found")
    discount_on = _discount_date(db, line, invoice) if discount_rappen > 0 else None
    if discount_rappen > 0 and discount_on is None:
        # vor jeder Buchung: kein halber Stand (Zahlung ohne Skonto)
        raise BankStatementError("Die MWST ist bis heute abgerechnet; das Skonto lässt sich erst morgen buchen.",
                                 code="supplier_vat_period_settled")
    try:
        payment, tx_ids = supplier_invoice_service.add_payment(
            db, invoice, actor_user_id=actor_user_id, amount_rappen=-int(line.amount_rappen),
            paid_on=line.value_date or line.booking_date or swiss_today(), finance_account=account, source="bank",
        )
    except supplier_invoice_service.SupplierInvoiceError as exc:
        raise BankStatementError(str(exc), code=f"supplier_{exc.code}", params=getattr(exc, "params", None)) from exc
    line.supplier_invoice_payment_id = payment.id
    line.finance_transaction_id = tx_ids[0] if tx_ids else None
    line.booked_transaction_ids = sorted(tx_ids)
    if discount_rappen > 0:
        # Skonto mitbuchen (1.19 GP6b): nur wenn danach genau der Rest bleibt (Rechnung damit voll beglichen)
        db.refresh(invoice)
        if invoice.total_rappen - invoice.paid_rappen == discount_rappen:
            try:
                discount = supplier_invoice_service.add_reduction(
                    db, invoice, kind="discount", actor_user_id=actor_user_id, amount_rappen=discount_rappen,
                    on=discount_on, source="bank",
                )
            except supplier_invoice_service.SupplierInvoiceError as exc:
                raise BankStatementError(str(exc), code=f"supplier_{exc.code}", params=getattr(exc, "params", None)) from exc
            line.supplier_discount_payment_id = discount.id
            line.booked_transaction_ids = sorted(set(tx_ids) | set(discount.transaction_ids or []))
    _mark_booked(line, auto=auto, actor_user_id=actor_user_id)
    db.flush()


def _supplier_invoice_or_error(db: Session, tenant_id: int, public_id: uuid.UUID):
    from app.models.supplier_invoice_entities import SupplierInvoice

    invoice = public_id_service.get_by_public_id(db, SupplierInvoice, public_id, tenant_id=tenant_id)
    if invoice is None:
        raise BankStatementError("Lieferantenrechnung nicht gefunden.", code="supplier_invoice_not_found")
    return invoice


def _book_simple(db: Session, line: BankStatementLine, *, category_id: int | None, actor_user_id: int | None) -> None:
    """Zeile als einfache Buchung auf dem Geldkonto buchen (keine Rechnung). Betrag vorzeichenbehaftet."""
    description = (line.remittance or line.counterparty_name or "Kontoauszug").strip()[:200]
    tx = FinanceTransaction(
        account_id=line.finance_account_id,
        book_id=line.book_id,
        amount=_rappen_to_decimal(line.amount_rappen),
        description=description,
        transaction_date=line.value_date or line.booking_date or swiss_today(),
        category_id=category_id,
    )
    db.add(tx)
    db.flush()
    line.finance_transaction_id = tx.id
    line.booked_transaction_ids = [tx.id]
    _mark_booked(line, auto=False, actor_user_id=actor_user_id)
    db.flush()


# ── Bestätigen (einzeln/gesammelt) ──────────────────────────────────────────────────────────────


def confirm_line(
    db: Session, line: BankStatementLine, *, actor_user_id: int, has_invoicing: bool,
    override_invoice_public_id: uuid.UUID | None = None, category_public_id: uuid.UUID | None = None,
    override_supplier_invoice_public_id: uuid.UUID | None = None, overpayment: str | None = None,
    refund_order_public_id: uuid.UUID | None = None,
) -> None:
    """Bestätigt den Vorschlag einer Zeile (oder eine vom Nutzer gewählte Rechnung/Lieferantenrechnung/Kategorie).
    ``overpayment``: Wahl für einen Überzahlungs-Rest (credit | refund | keep, 1.19 Ü1), ohne Angabe Schwelle bzw. Guthaben."""
    line = lock_row(db, line)  # Doppelklick/zweiter Kassier: nicht zweimal buchen
    if line.status in ("booked", "ignored"):
        raise BankStatementError("Diese Zeile ist bereits entschieden.", code="already_decided")

    if override_supplier_invoice_public_id is not None:
        invoice = _supplier_invoice_or_error(db, line.tenant_id, override_supplier_invoice_public_id)
        _book_supplier_payment(db, line, invoice, auto=False, actor_user_id=actor_user_id)
        return

    if override_invoice_public_id is not None:
        if not has_invoicing:
            raise BankStatementError("Das Rechnungsmodul ist nicht eingeschaltet.", code="no_invoicing")
        invoice = public_id_service.get_by_public_id(db, Invoice, override_invoice_public_id, tenant_id=line.tenant_id)
        if invoice is None:
            raise BankStatementError("Rechnung nicht gefunden.", code="invoice_not_found")
        _book_invoice_payment(db, line, invoice, auto=False, actor_user_id=actor_user_id, overpayment=overpayment,
                              refund_order_public_id=refund_order_public_id)
        return

    if category_public_id is not None:
        category = _resolve_category(db, line.tenant_id, line.book_id, category_public_id)
        _book_simple(db, line, category_id=category.id, actor_user_id=actor_user_id)
        return

    suggestion = line.suggestion or {}
    kind = suggestion.get("type")
    if kind == "invoice_payment":
        if not has_invoicing:
            raise BankStatementError("Das Rechnungsmodul ist nicht eingeschaltet.", code="no_invoicing")
        inv_pub = suggestion.get("invoice_public_id")
        invoice = public_id_service.get_by_public_id(db, Invoice, uuid.UUID(inv_pub), tenant_id=line.tenant_id) if inv_pub else None
        if invoice is None:
            raise BankStatementError("Die vorgeschlagene Rechnung ist nicht mehr vorhanden.", code="invoice_not_found")
        _book_invoice_payment(db, line, invoice, auto=False, actor_user_id=actor_user_id, overpayment=overpayment,
                              refund_order_public_id=refund_order_public_id)
        return
    if kind == "credit_refund":
        _book_credit_refund(db, line, suggestion, actor_user_id=actor_user_id)
        return
    if kind == "supplier_payment":
        sup_pub = suggestion.get("supplier_invoice_public_id")
        if not sup_pub:
            raise BankStatementError("Die vorgeschlagene Lieferantenrechnung fehlt.", code="supplier_invoice_not_found")
        invoice = _supplier_invoice_or_error(db, line.tenant_id, uuid.UUID(sup_pub))
        _book_supplier_payment(db, line, invoice, auto=False, actor_user_id=actor_user_id,
                               discount_rappen=int(suggestion.get("discount_rappen") or 0))
        return
    if kind == "simple_booking":
        cat_pub = suggestion.get("category_public_id")
        category = _resolve_category(db, line.tenant_id, line.book_id, uuid.UUID(cat_pub)) if cat_pub else None
        if category is None:
            raise BankStatementError("Für diese Buchung ist eine Kategorie nötig.", code="category_required")
        _book_simple(db, line, category_id=category.id, actor_user_id=actor_user_id)
        return
    raise BankStatementError("Für diese Zeile gibt es keinen bestätigbaren Vorschlag.", code="no_suggestion")


def _resolve_category(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID):
    from app.models.entities import LedgerAccount

    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id or account.is_group or account.is_archived:
        raise BankStatementError("Kategorie nicht gefunden (anderes Buch oder Gruppe?).", code="category_invalid")
    return account


def ignore_line(db: Session, line: BankStatementLine, *, actor_user_id: int) -> None:
    line = lock_row(db, line)
    if line.status == "booked":
        raise BankStatementError("Eine gebuchte Zeile kann nicht ignoriert werden (erst rückgängig machen).", code="already_booked")
    line.status = "ignored"
    line.decided_by = actor_user_id
    line.decided_at = _now()
    db.flush()


# ── Vollautomatik (nur exact, nie buchübergreifend) ──────────────────────────────────────────────


def auto_book_exact(db: Session, record: BankStatementImport, *, actor_user_id: int | None) -> int:
    """Bucht automatisch nur Zeilen mit sicherem Treffer (``exact``) und nur innerhalb des Buchs.
    Jede Auto-Buchung ist ``auto=true``, auditiert und rückgängig machbar. Gibt die Anzahl zurück."""
    lines = list(
        db.scalars(
            select(BankStatementLine).where(
                BankStatementLine.import_id == record.id, BankStatementLine.status == "suggested"
            )
        )
    )
    booked = 0
    for line in lines:
        suggestion = line.suggestion or {}
        on = line.value_date or line.booking_date
        if on is not None and fiscal_year_service.closed_year_for(db, line.book_id, on) is not None:
            continue  # Valuta im abgeschlossenen Jahr: nie automatisch, die Zeile bleibt Vorschlag (sonst scheitert der Import)
        if suggestion.get("confidence") == "exact" and suggestion.get("type") == "supplier_payment":
            # Lieferantenzahlung (1.19 GP6): nur der eindeutige Treffer, im Buch des Geldkontos, unter Zeilensperre neu geprüft
            from app.models.supplier_invoice_entities import SupplierInvoice
            from app.services import supplier_invoice_service

            sup_pub = suggestion.get("supplier_invoice_public_id")
            invoice = public_id_service.get_by_public_id(db, SupplierInvoice, uuid.UUID(sup_pub), tenant_id=record.tenant_id) if sup_pub else None
            if invoice is None or invoice.book_id != line.book_id:
                continue
            db.execute(select(SupplierInvoice.id).where(SupplierInvoice.id == invoice.id).with_for_update())
            db.refresh(invoice)
            discount = int(suggestion.get("discount_rappen") or 0)
            if invoice.status not in ("open", "partially_paid") or -line.amount_rappen + discount > invoice.total_rappen - invoice.paid_rappen:
                continue
            if discount > 0 and _discount_date(db, line, invoice) is None:
                continue  # Skonto erst nach der abgerechneten MWST-Periode buchbar: Zeile bleibt Vorschlag
            if supplier_invoice_service.cashbook_vat_blocked(db, invoice, amount_rappen=-int(line.amount_rappen),
                                                             on=line.value_date or line.booking_date or swiss_today()):
                continue  # Kassenbuch: Vorsteuer in abgerechneter MWST-Periode (Entscheid 30.12.) - Zeile bleibt Vorschlag
            _book_supplier_payment(db, line, invoice, auto=True, actor_user_id=actor_user_id, discount_rappen=discount)
            booked += 1
            continue
        if suggestion.get("confidence") != "exact" or suggestion.get("type") != "invoice_payment":
            continue
        if suggestion.get("cross_book"):
            continue  # buchübergreifend nie automatisch (zu heikel, F-später)
        inv_pub = suggestion.get("invoice_public_id")
        invoice = public_id_service.get_by_public_id(db, Invoice, uuid.UUID(inv_pub), tenant_id=record.tenant_id) if inv_pub else None
        if invoice is None or invoice.status not in ("issued", "partially_paid") or invoice.book_id != line.book_id:
            continue  # auch bei veraltetem Vorschlag nie automatisch buchübergreifend (kein automatischer Innentransfer)
        # Zeilensperre auf der Rechnung: zwei gleichzeitige Importe desselben Zahlungseingangs können
        # nicht beide buchen (der zweite sieht den geänderten offenen Betrag unter der Sperre).
        db.execute(select(Invoice.id).where(Invoice.id == invoice.id).with_for_update())
        if _open_rappen(db, invoice) != line.amount_rappen:
            continue  # zwischenzeitlich verändert: nicht mehr sicher
        _book_invoice_payment(db, line, invoice, auto=True, actor_user_id=actor_user_id)
        booked += 1
    if booked:
        record.auto_booked_count += booked
        audit.log(
            db, action="finance.bank_auto_booked", tenant_id=record.tenant_id, actor_user_id=actor_user_id,
            entity_type="bank_statement_import", entity_id=record.id, details={"count": booked}, commit=False,
        )
    db.flush()
    return booked


# ── Rückgängig (nur im offenen Jahr) ─────────────────────────────────────────────────────────────


def undo_line(db: Session, line: BankStatementLine, *, actor_user_id: int, today: date | None = None) -> None:
    """Macht eine gebuchte Zeile rückgängig: Storno der Zahlung/Buchung, Rechnung wieder offen,
    Saldo wiederhergestellt. Nur wenn die Original-Buchung in einem offenen Jahr liegt."""
    line = lock_row(db, line)
    if line.status != "booked":
        raise BankStatementError("Nur gebuchte Zeilen lassen sich rückgängig machen.", code="not_booked")
    today = today or swiss_today()

    if line.supplier_invoice_payment_id is not None:
        # Lieferantenzahlung (1.19 GP6): der Dienst storniert genau die Buchungen der Zahlung und teilt neu auf
        from app.models.supplier_invoice_entities import SupplierInvoicePayment
        from app.services import supplier_invoice_service

        payment = db.get(SupplierInvoicePayment, line.supplier_invoice_payment_id)
        discount = db.get(SupplierInvoicePayment, line.supplier_discount_payment_id) if line.supplier_discount_payment_id else None
        try:
            if discount is not None:
                supplier_invoice_service.reverse_payment(db, discount, actor_user_id=actor_user_id, today=today, note="Storno Bankabgleich")
            supplier_invoice_service.reverse_payment(db, payment, actor_user_id=actor_user_id, today=today, note="Storno Bankabgleich")
        except supplier_invoice_service.SupplierInvoiceError as exc:
            raise BankStatementError(str(exc), code=f"supplier_{exc.code}") from exc
        line.status = "suggested"
        line.supplier_invoice_payment_id = None
        line.supplier_discount_payment_id = None
        line.finance_transaction_id = None
        line.booked_transaction_ids = None
        line.auto = False
        line.undone_at = _now()
        line.undone_by = actor_user_id
        audit.log(
            db, action="finance.bank_undo", tenant_id=line.tenant_id, actor_user_id=actor_user_id,
            entity_type="bank_statement_line", entity_id=line.id, details={"supplier": True}, commit=False,
        )
        db.flush()
        return

    from app.models.entities import FinanceCreditBalance
    from app.services import credit_balance_service as cbs

    if (line.suggestion or {}).get("type") == "credit_refund" and line.finance_transaction_id is not None:
        raise BankStatementError("Eine abgeglichene Rückzahlung lässt sich nicht rückgängig machen.", code="refund_final")
    tx_ids = list(line.booked_transaction_ids or [])
    if not tx_ids and line.finance_transaction_id:
        tx_ids = [line.finance_transaction_id]
    txs = [tx for tid in tx_ids if (tx := db.get(FinanceTransaction, tid)) is not None]
    # Guthaben aus dieser Zeile (1.19 Ü1): nur solange offen bzw. die Rückzahlung noch nicht heruntergeladen ist
    for credit in db.scalars(select(FinanceCreditBalance).where(
        FinanceCreditBalance.tenant_id == line.tenant_id, FinanceCreditBalance.source_bank_line_id == line.id,
        FinanceCreditBalance.parent_id.is_(None), FinanceCreditBalance.status != "voided",
    )):
        try:
            if credit.status == "refund_pending":
                cbs.cancel_refund(db, credit, actor_user_id=actor_user_id)
            cbs.void_for_undo(db, credit)
        except cbs.CreditBalanceError as exc:
            raise BankStatementError(str(exc), code=f"credit_{exc.code}") from exc

    # Rückgängig nur, wenn KEINE der zugehörigen Buchungen in einem abgeschlossenen Jahr liegt
    # (je Buch geprüft; die Zahlung kann buchübergreifend in einem anderen Buch liegen).
    for tx in txs:
        if fiscal_year_service.closed_year_for(db, tx.book_id, tx.transaction_date) is not None:
            raise BankStatementError("Das Geschäftsjahr der Buchung ist abgeschlossen; Rückgängig nicht möglich.", code="year_closed")

    # Storno ALLER beim Bestätigen erzeugten Buchungen (Zahlung, Kassenbuch-Splits, Rest), jede im offenen Jahr
    # ihres eigenen Buchs ... Der automatische Innentransfer (1.19 C2) wird als Paar storniert (beide Beine, gleiche
    # transfer_group), nie Bein für Bein.
    reversed_ids: dict[int, int] = {}
    transfer_groups = {tx.transfer_group for tx in txs if tx.transfer_group is not None}
    for group in sorted(transfer_groups, key=str):
        from app.services import finance_transfer_service

        try:
            finance_transfer_service.reverse_transfer(
                db, line.tenant_id, actor_user_id=actor_user_id, transfer_group=group, reason="Storno Bankabgleich", today=today,
                from_bank_undo=True,
            )
        except finance_transfer_service.TransferError as exc:
            raise BankStatementError(str(exc), code=f"cross_book_{exc.code}") from exc
        audit.log(
            db, action="finance.transfer_reversed", tenant_id=line.tenant_id, actor_user_id=actor_user_id,
            entity_type="bank_statement_line", entity_id=line.id,
            details={"transfer_group": str(group), "reason": "Storno Bankabgleich", "source": "bank"}, commit=False,
        )
    for tx in txs:
        if tx.transfer_group is not None:
            continue
        reverse_on = fiscal_year_service.booking_date_in_open_year(db, line.tenant_id, tx.book_id, today)
        new_id = _reverse_transaction(db, tx, reverse_on=reverse_on)
        if new_id is not None:
            reversed_ids[tx.id] = new_id

    # ... und Gegen-Zahlung (die Rechnung wird wieder offen). Im Kassenbuch bucht der Dienst die Neuaufteilung der
    # übrigen Zahlungen (1.19 MW3), damit Ertrag, Steuer und Rundung dem verbleibenden Zahlbetrag entsprechen.
    payment = db.get(InvoicePayment, line.invoice_payment_id) if line.invoice_payment_id else None
    if payment is not None:
        invoice = db.get(Invoice, payment.invoice_id)
        if invoice is not None:
            own = set(payment.transaction_ids or [])
            reversal_tx_ids = [reversed_ids[t] for t in reversed_ids if t in own]
            # Sperrgrund (2190): Gegenbuchungen ALLER Buchungen der Zahlung (ohne Überzahlungs-Rest) gehören zur Rückbuchung
            booking = set(payment.booking_ids or []) | own | ({payment.finance_transaction_id} if payment.finance_transaction_id else set())
            mirror_tx_ids = [reversed_ids[t] for t in reversed_ids if t in booking]
            reverse_on = fiscal_year_service.booking_date_in_open_year(db, line.tenant_id, invoice.book_id, today)
            try:
                invoice_service.reverse_payment(
                    db, payment, invoice, reverse_on=reverse_on, actor_user_id=actor_user_id,
                    reversal_tx_ids=reversal_tx_ids, note="Storno Bankabgleich", mirror_tx_ids=mirror_tx_ids,
                )
            except invoice_service.InvoiceError as exc:
                raise BankStatementError(str(exc), code=f"invoice_{exc.code}") from exc

    line.status = "suggested"
    line.invoice_payment_id = None
    line.finance_transaction_id = None
    line.booked_transaction_ids = None
    line.auto = False
    line.undone_at = _now()
    line.undone_by = actor_user_id
    audit.log(
        db, action="finance.bank_undo", tenant_id=line.tenant_id, actor_user_id=actor_user_id,
        entity_type="bank_statement_line", entity_id=line.id, details={}, commit=False,
    )
    db.flush()


def _reverse_transaction(db: Session, tx: FinanceTransaction, *, reverse_on: date) -> int | None:
    """Storno einer Buchung (Gegenbuchung); gibt die ID der Gegenbuchung zurück (None: schon storniert)."""
    if _is_reversed(db, tx.id) or tx.reversal_of_id is not None:
        return None
    reversal = (
        FinanceTransaction(
            account_id=tx.account_id, book_id=tx.book_id, amount=-tx.amount, description=tx.description,
            transaction_date=reverse_on, category_id=tx.category_id, event_id=tx.event_id,
            # Storno zählt zu denselben Kostenstellen (Projekt: DB-Invariante hocx_finance_tx_project, 1.19 P3)
            task_package_id=tx.task_package_id, project_id=tx.project_id,
            reversal_of_id=tx.id, reversal_reason="Storno Bankabgleich",
        )
    )
    db.add(reversal)
    db.flush()
    return reversal.id


def _is_reversed(db: Session, tx_id: int) -> bool:
    return db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.reversal_of_id == tx_id)) is not None


# ── Listen / Zählungen für die UI ─────────────────────────────────────────────────────────────────


def bucket_counts(db: Session, record: BankStatementImport) -> dict[str, int]:
    """Zählt offene Zeilen je UI-Spalte (eindeutig/zu prüfen/ohne Zuordnung) plus gebucht/ignoriert."""
    counts = {"clear": 0, "review": 0, "unassigned": 0, "booked": 0, "ignored": 0}
    for line in db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == record.id)):
        if line.status == "booked":
            counts["booked"] += 1
        elif line.status == "ignored":
            counts["ignored"] += 1
        else:
            counts[bank_match.confidence_bucket(line.suggestion)] += 1
    return counts


def open_line_count(db: Session, tenant_id: int, finance_account_id: int) -> int:
    return int(
        db.scalar(
            select(func.count()).select_from(BankStatementLine).where(
                BankStatementLine.tenant_id == tenant_id,
                BankStatementLine.finance_account_id == finance_account_id,
                BankStatementLine.status.in_(("new", "suggested")),
            )
        )
        or 0
    )
