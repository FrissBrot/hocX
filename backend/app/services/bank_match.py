"""Abgleich der Kontoauszugs-Zeilen gegen offene Rechnungen bzw. einfache Buchungen (F6, 1.18).

Die Regeln (Spezifikation finanzen-BAU-PRUEFUNG.md §F6, unabhängig im Test nachgerechnet):

1. **Referenz** = offene Rechnung desselben Mandanten **und** Betrag = offen  ⇒ ``exact``.
2. Referenz gefunden, Betrag ≠ offen                                          ⇒ ``unclear`` (Teil-/Überzahlung).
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

Nur Gutschriften (``amount_rappen > 0``) werden gegen Rechnungen abgeglichen; Belastungen laufen über
Regel 5 (einfache Buchung). Mandantentrennung: jede Abfrage ist auf ``tenant_id``/``book_id`` gescoped;
eine fremde Referenz wird nie gefunden.
"""

from __future__ import annotations

import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import BankStatementLine, FinanceTransaction, Invoice, LedgerAccount
from app.services import invoice_service

_OPEN_STATUS = ("issued", "partially_paid")
_SETTLED_STATUS = ("paid", "credited")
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
    settled = sum(p.amount_rappen for p in invoice_service.payments_of(db, invoice.id))
    return invoice.total_rappen - settled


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
                reason = "reference_overpaid" if amount > open_rappen else "reference_partial"
                return _suggestion(type_="invoice_payment", confidence="unclear", reason=reason,
                                   invoice=invoice, open_rappen=open_rappen, cross_book=cross_book)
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
