"""Abgleich der Kontoauszugs-Zeilen gegen offene Rechnungen bzw. einfache Buchungen (F6, 1.18).

Die Regeln (Spezifikation finanzen-BAU-PRUEFUNG.md §F6, unabhängig im Test nachgerechnet):

1. **Referenz** = offene Rechnung desselben Mandanten **und** Betrag = offen  ⇒ ``exact``.
2. Referenz gefunden, Betrag ≠ offen                                          ⇒ ``unclear`` (Teil-/Überzahlung;
   «offen» schliesst offene Mahngebühren ein, 1.19 M2 - ohne Gebühr bezahlt ⇒ ``reference_without_fees``).
3. Referenz auf eine bereits bezahlte/abgeschlossene Rechnung                 ⇒ ``unclear`` «Doppelzahlung».
4. Ohne Referenz: Betrag + Name der Person (gefaltet) eindeutig               ⇒ ``probable``.
5. Ohne passende Rechnung (oder ohne ``invoicing``): Vorschlag einfache Buchung
   mit Kategorie aus früheren Buchungen derselben Gegenpartei / Bankspesen    ⇒ ``probable`` / ``unclear``.

Buch-Überlagerung (finanzen-buecher-BAU-PRUEFUNG.md, offene Klärung Nr. 6): der Abgleich sucht
**im Buch des Geldkontos**. Nur die eindeutige Referenz darf buchübergreifend treffen (sie ist je
Mandant eindeutig): liegt die passende offene Rechnung in einem ANDEREN Buch, wird sie als Vorschlag
angeboten (``cross_book``); die Bestätigung bucht die Zahlung im Buch der Rechnung. Namensabgleich
(Regel 4) bleibt auf das Buch des Geldkontos beschränkt (sonst mehrdeutig). Kein automatischer
Innentransfer (F-später).

Nur Gutschriften (``amount_rappen > 0``) werden gegen Rechnungen abgeglichen. **Belastungen** (1.19 GP6) werden gegen
offene **Lieferantenrechnungen** im Buch des Geldkontos abgeglichen, bevor Regel 5 greift:

S1. EndToEndId der Zahlungsauftrag-Zeile (``PO{Auftrag}L{Zeile}``, von hocX im pain.001 vergeben) und Betrag = Zeile ≤ offen
    ⇒ ``exact``; Rechnung schon bezahlt ⇒ ``unclear`` «Doppelzahlung».
S2. Referenz (QRR/SCOR) = Referenz der Rechnung, Betrag = offen, IBAN der Gegenpartei leer oder gleich ⇒ ``exact``.
S3. IBAN der Gegenpartei = IBAN der Rechnung und Betrag = offen, eindeutig ⇒ ``probable``. Mandantentrennung: jede Abfrage ist auf ``tenant_id``/``book_id`` gescoped;
eine fremde Referenz wird nie gefunden.
"""

from __future__ import annotations

import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

import re

from app.models.entities import BankStatementLine, FinanceTransaction, Invoice, LedgerAccount, PaymentOrder, PaymentOrderLine
from app.models.supplier_invoice_entities import OPEN_STATUSES as _SUPPLIER_OPEN, SupplierInvoice
from app.services import invoice_service

_E2E_RE = re.compile(r"^PO(\d{1,18})L(\d{1,6})$")

_OPEN_STATUS = ("issued", "partially_paid")
_SETTLED_STATUS = ("paid", "credited", "written_off")
# Textmuster für Bankspesen (Regel 5): deutsch/französisch/italienisch/englisch.
_FEE_PATTERNS = ("gebühr", "spesen", "kontofuehrung", "kontoführung", "frais", "commission", "spese", "fee", "charge")


def _fold(value: str | None) -> str:
    """Vergleichsform eines Namens: ohne Akzente, Gross-/Kleinschreibung, Mehrfach-Leerzeichen."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    cleaned = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(cleaned.split())


def _open_rappen(db: Session, invoice: Invoice) -> int:
    """Offener Betrag inkl. offener Mahngebühren (1.19 M2, ``invoice_service.open_total_rappen``)."""
    return invoice_service.open_total_rappen(db, invoice)


def _invoice_by_reference(db: Session, tenant_id: int, reference: str) -> Invoice | None:
    """Rechnung mit genau dieser Referenz (je Mandant eindeutig, über alle Bücher). Tenant-scoped."""
    normalized = reference.replace(" ", "").upper()
    return db.scalar(
        select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.reference == normalized)
    ) or db.scalar(
        # QRR-Referenzen sind reine Ziffern (ohne Gross-/Kleinschreibung); Rückfall ohne Upper.
        select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.reference == reference.replace(" ", ""))
    )


def _name_amount_match(db: Session, tenant_id: int, book_id: int, name: str, amount_rappen: int) -> list[Invoice]:
    """Offene Rechnungen im Buch, deren Empfängername (gefaltet) passt und deren offener Betrag genau
    dem Zahlbetrag entspricht."""
    folded = _fold(name)
    if not folded:
        return []
    candidates = db.scalars(
        select(Invoice).where(
            Invoice.tenant_id == tenant_id,
            Invoice.book_id == book_id,
            Invoice.status.in_(_OPEN_STATUS),
        )
    )
    matches: list[Invoice] = []
    for invoice in candidates:
        snapshot_name = (invoice.recipient_snapshot or {}).get("name", "")
        if _fold(snapshot_name) == folded and _open_rappen(db, invoice) == amount_rappen:
            matches.append(invoice)
    return matches


def _previous_category(db: Session, line: BankStatementLine) -> LedgerAccount | None:
    """Kategorie aus einer früheren, gebuchten Zeile derselben Gegenpartei auf demselben Geldkonto."""
    key_iban = (line.counterparty_iban or "").replace(" ", "")
    folded = _fold(line.counterparty_name)
    if not key_iban and not folded:
        return None
    previous = db.scalars(
        select(BankStatementLine).where(
            BankStatementLine.finance_account_id == line.finance_account_id,
            BankStatementLine.status == "booked",
            BankStatementLine.finance_transaction_id.is_not(None),
            BankStatementLine.id != line.id,
        ).order_by(BankStatementLine.id.desc()).limit(200)
    )
    for candidate in previous:
        same = (key_iban and (candidate.counterparty_iban or "").replace(" ", "") == key_iban) or (
            folded and _fold(candidate.counterparty_name) == folded
        )
        if not same:
            continue
        tx = db.get(FinanceTransaction, candidate.finance_transaction_id)
        if tx is not None and tx.category_id is not None:
            category = db.get(LedgerAccount, tx.category_id)
            if category is not None and not category.is_group and not category.is_archived:
                return category
    return None


def _suggestion(
    *, type_: str, confidence: str, reason: str, invoice: Invoice | None = None, open_rappen: int | None = None,
    cross_book: bool = False, category: LedgerAccount | None = None,
) -> dict:
    data: dict = {"type": type_, "confidence": confidence, "reason": reason, "cross_book": cross_book}
    if invoice is not None:
        data["invoice_public_id"] = str(invoice.public_id)
        data["invoice_number"] = invoice.number
        data["invoice_book_id"] = invoice.book_id
    if open_rappen is not None:
        data["open_rappen"] = open_rappen
    if category is not None:
        data["category_public_id"] = str(category.public_id)
        data["category_name"] = category.name or category.template_key
    return data


def _supplier_suggestion(*, confidence: str, reason: str, invoice: SupplierInvoice, discount: int = 0) -> dict:
    data = {
        "type": "supplier_payment", "confidence": confidence, "reason": reason, "cross_book": False,
        "supplier_invoice_public_id": str(invoice.public_id), "supplier_invoice_number": invoice.number,
        "open_rappen": int(invoice.total_rappen) - int(invoice.paid_rappen),
    }
    if discount:
        data["discount_rappen"] = int(discount)  # Skonto, das beim Bestätigen mitgebucht wird (1.19 GP6b)
    return data


def _credit_refund_match(db: Session, line: BankStatementLine, order_id: int, position: int, debit: int) -> dict | None:
    """S0 (1.19 Ü3): Rückzahlung eines Guthabens über den Zahlungsauftrag - EndToEndId und Betrag = Guthaben ⇒ ``exact``."""
    from app.models.entities import FinanceCreditBalance

    row = db.execute(
        select(PaymentOrderLine, FinanceCreditBalance)
        .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.order_id)
        .join(FinanceCreditBalance, FinanceCreditBalance.id == PaymentOrderLine.credit_balance_id)
        .where(PaymentOrder.id == order_id, PaymentOrder.tenant_id == line.tenant_id, PaymentOrderLine.position == position,
               FinanceCreditBalance.book_id == line.book_id)
    ).first()
    if row is None:
        return None
    _po_line, credit = row
    ok = credit.status == "refund_pending" and debit == int(credit.amount_rappen)
    return {"type": "credit_refund", "confidence": "exact" if ok else "unclear",
            "reason": "credit_refund" if ok else "credit_refund_differs", "cross_book": False,
            "credit_balance_public_id": str(credit.public_id), "open_rappen": int(credit.amount_rappen)}


def _supplier_match(db: Session, line: BankStatementLine) -> dict | None:
    """Regeln S1-S3 für eine Belastung (nur CHF, nur im Buch des Geldkontos)."""
    debit = -int(line.amount_rappen)
    cp_iban = (line.counterparty_iban or "").replace(" ", "").upper()
    e2e = _E2E_RE.match((line.end_to_end_id or "").strip())
    if e2e:
        refund = _credit_refund_match(db, line, int(e2e.group(1)), int(e2e.group(2)), debit)
        if refund is not None:
            return refund
        row = db.execute(
            select(PaymentOrderLine, SupplierInvoice)
            .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.order_id)
            .join(SupplierInvoice, SupplierInvoice.id == PaymentOrderLine.supplier_invoice_id)
            .where(PaymentOrder.id == int(e2e.group(1)), PaymentOrder.tenant_id == line.tenant_id,
                   PaymentOrderLine.position == int(e2e.group(2)), SupplierInvoice.book_id == line.book_id)
        ).first()
        if row is not None:
            po_line, invoice = row
            open_rappen = int(invoice.total_rappen) - int(invoice.paid_rappen)
            if invoice.status in _SUPPLIER_OPEN:
                discount = int(po_line.supplier_discount_rappen or 0)
                if debit == int(po_line.amount_rappen) and debit + discount <= open_rappen:
                    return _supplier_suggestion(confidence="exact", reason="supplier_order_line", invoice=invoice,
                                                discount=discount if debit + discount == open_rappen else 0)
                return _supplier_suggestion(confidence="unclear", reason="supplier_amount_differs", invoice=invoice)
            if invoice.status == "paid":
                return _supplier_suggestion(confidence="unclear", reason="supplier_double", invoice=invoice)
    candidates = list(db.scalars(select(SupplierInvoice).where(
        SupplierInvoice.tenant_id == line.tenant_id, SupplierInvoice.book_id == line.book_id,
        SupplierInvoice.status.in_(_SUPPLIER_OPEN),
    )))
    from app.services.supplier_invoice_service import skonto_for

    on = line.value_date or line.booking_date

    def matched_discount(inv: SupplierInvoice) -> int | None:
        """0 = Belastung = offener Betrag; > 0 = Belastung = offen − gültiges Skonto; None = passt nicht."""
        rest = int(inv.total_rappen) - int(inv.paid_rappen)
        if debit == rest:
            return 0
        skonto = skonto_for(inv, on)
        if skonto and debit == rest - skonto:
            return skonto
        return None

    reference = (line.reference or "").replace(" ", "").upper()
    if reference:
        by_ref = [inv for inv in candidates if inv.reference and inv.reference.upper() == reference
                  and (not cp_iban or (inv.creditor_iban or "") == cp_iban)]
        if len(by_ref) == 1:
            invoice = by_ref[0]
            discount = matched_discount(invoice)
            if discount is not None:
                return _supplier_suggestion(confidence="exact", reason="supplier_reference", invoice=invoice, discount=discount)
            return _supplier_suggestion(confidence="unclear", reason="supplier_amount_differs", invoice=invoice)
    if cp_iban:
        by_iban = [(inv, d) for inv in candidates if (inv.creditor_iban or "") == cp_iban
                   for d in [matched_discount(inv)] if d is not None]
        if len(by_iban) == 1:
            return _supplier_suggestion(confidence="probable", reason="supplier_iban_amount", invoice=by_iban[0][0],
                                        discount=by_iban[0][1])
    return None


def match_line(db: Session, line: BankStatementLine, *, has_invoicing: bool) -> dict:
    """Berechnet den Abgleichsvorschlag für eine Zeile (verändert die Zeile NICHT). Reine Lesefunktion;
    der aufrufende Dienst schreibt ``suggestion``/``status``."""
    tenant_id = line.tenant_id
    book_id = line.book_id
    amount = line.amount_rappen
    # Rechnungsabgleich nur in Franken (Release 1.18 nur CHF): eine Fremdwährung wird nie 1:1 gegen
    # eine CHF-Rechnung als Treffer gewertet, sondern läuft über die einfache Buchung (Regel 5).
    can_match_invoice = has_invoicing and amount > 0 and line.currency == "CHF"

    # Nur Gutschriften und nur mit Rechnungsmodul gegen Rechnungen abgleichen.
    if can_match_invoice and line.reference:
        invoice = _invoice_by_reference(db, tenant_id, line.reference)
        if invoice is not None:
            cross_book = invoice.book_id != book_id
            if invoice.status in _OPEN_STATUS:
                open_rappen = _open_rappen(db, invoice)
                if amount == open_rappen:
                    return _suggestion(type_="invoice_payment", confidence="exact", reason="reference_exact",
                                       invoice=invoice, open_rappen=open_rappen, cross_book=cross_book)
                fees_open = int(invoice.fees_rappen or 0) - int(invoice.fees_paid_rappen or 0)
                if amount > open_rappen:
                    reason = "reference_overpaid"
                    from app.models.entities import FinanceBook
                    from app.services import credit_balance_service

                    # Vorschlag für den Rest (1.19 Ü1/Ü4): unter der Schwelle des Buchs Einnahme, sonst Guthaben
                    data = _suggestion(type_="invoice_payment", confidence="unclear", reason=reason, invoice=invoice,
                                       open_rappen=open_rappen, cross_book=cross_book)
                    data["overpayment_default"] = credit_balance_service.resolve_choice(
                        db.get(FinanceBook, invoice.book_id), amount - open_rappen, None)
                    return data
                elif fees_open > 0 and amount == open_rappen - fees_open:
                    # 1.19 M2: Rechnungsbetrag ohne die Mahngebühr bezahlt - nach OR 85 tilgt die Zahlung zuerst die Gebühr
                    reason = "reference_without_fees"
                else:
                    reason = "reference_partial"
                return _suggestion(type_="invoice_payment", confidence="unclear", reason=reason,
                                   invoice=invoice, open_rappen=open_rappen, cross_book=cross_book)
            if invoice.status == "written_off":
                # 1.19 M7: späte Zahlung auf eine ausgebuchte Rechnung - zuerst die Ausbuchung stornieren
                return _suggestion(type_="invoice_payment", confidence="unclear", reason="reference_written_off",
                                   invoice=invoice, open_rappen=0, cross_book=cross_book)
            if invoice.status in _SETTLED_STATUS:
                return _suggestion(type_="invoice_payment", confidence="unclear", reason="reference_double",
                                   invoice=invoice, open_rappen=0, cross_book=cross_book)
            # draft/cancelled mit dieser Referenz: wie keine Rechnung -> weiter.

    # Regel 4: ohne (passende) Referenz, Betrag + Name eindeutig.
    if can_match_invoice and line.counterparty_name:
        matches = _name_amount_match(db, tenant_id, book_id, line.counterparty_name, amount)
        if len(matches) == 1:
            invoice = matches[0]
            return _suggestion(type_="invoice_payment", confidence="probable", reason="name_amount",
                               invoice=invoice, open_rappen=_open_rappen(db, invoice), cross_book=False)

    # Regeln S1-S3 (1.19 GP6): Belastung gegen eine offene Lieferantenrechnung im Buch des Geldkontos.
    if amount < 0 and line.currency == "CHF":
        supplier = _supplier_match(db, line)
        if supplier is not None:
            return supplier

    # Regel 5: einfache Buchung. Kategorie aus früherer Buchung derselben Gegenpartei oder Bankspesen.
    category = _previous_category(db, line)
    if category is not None:
        return _suggestion(type_="simple_booking", confidence="probable", reason="counterparty_category", category=category)
    text = f"{line.remittance or ''} {line.counterparty_name or ''}".casefold()
    if amount < 0 and any(pattern in text for pattern in _FEE_PATTERNS):
        return _suggestion(type_="simple_booking", confidence="probable", reason="bank_fee")
    return _suggestion(type_="simple_booking", confidence="unclear", reason="no_match")


def confidence_bucket(suggestion: dict | None) -> str:
    """Ordnet eine Zeile einer der drei UI-Spalten zu: eindeutig · zu prüfen · ohne Zuordnung.

    * ``clear`` (Eindeutig): sichere Rechnungs-Treffer (``exact``) - nur diese bucht die Vollautomatik
      und der Sammelknopf «alle n eindeutigen bestätigen».
    * ``review`` (Zu prüfen): Vorschlag da, aber nicht sicher (``probable`` oder ``unclear`` mit Rechnung
      bzw. mit Kategorie/Bankspesen).
    * ``unassigned`` (Ohne Zuordnung): kein brauchbarer Vorschlag (``no_match``)."""
    if not suggestion:
        return "unassigned"
    if suggestion.get("confidence") == "exact":
        return "clear"
    if suggestion.get("reason") == "no_match":
        return "unassigned"
    return "review"
