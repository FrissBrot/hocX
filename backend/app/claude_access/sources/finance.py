"""Finanzzahlen für das Werkzeug ``finance_numbers`` (hocX 1.18, Paket FK).

«Zahlen rechnet hocX selbst»: Summen und Salden kommen aus zwei Sichten (Migration 1780), nie aus dem
Modell. Die Werkzeug-Rolle ``hocx_assistant`` liest **nur** diese beiden Sichten (SELECT nur darauf,
keine Finanz-Basistabellen); die Sichten sind mandantengebunden (``hocx_rls_tenant()``) und liefern
ausschliesslich Aggregate ohne Personenspalten, Rechnungsnummern, Referenzen, Belege oder IBAN.

- ``v_assistant_finance_year``: Erfolgsrechnung je (Buch, Geschäftsjahr) - Ertrag/Aufwand in Rappen,
  Ergebnis = Ertrag − Aufwand (gleiche Vorzeichen wie ``accounting_math.signed_balance``).
- ``v_assistant_finance_open``: aktuelle Kennzahlen je Buch (Lang-Format, Spalte ``metric``): offene und
  überfällige Rechnungen (Anzahl, Summe), bezahlte Beiträge je Lauf, offene Kontoauszugsposten (Anzahl),
  Saldo je Geldkonto (Kontoname, nie IBAN).

Die Beträge gehen im Werkzeug durch ``Pseudonymizer.amount`` (``[Betrag n]``), Kontonamen durch die
Maskierung; nur Anzahlen bleiben Klartext.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext

# Kennzahlen des «open»-Aggregats (Spalte ``metric`` der Sicht)
OPEN_METRICS: tuple[str, ...] = ("invoices_open", "invoices_overdue", "dues_paid", "bank_open", "account_balance")


@dataclass(frozen=True)
class YearRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    fiscal_year_public_id: uuid.UUID
    fiscal_year_label: str
    year_start: str
    year_end: str
    year_status: str
    ertrag_rappen: int
    aufwand_rappen: int

    @property
    def ergebnis_rappen(self) -> int:
        return self.ertrag_rappen - self.aufwand_rappen


@dataclass(frozen=True)
class OpenRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    metric: str
    ref_public_id: uuid.UUID | None
    label: str | None
    item_count: int
    sum_rappen: int | None


_YEAR_SQL = text(
    """
    SELECT book_public_id, book_name, currency,
           fiscal_year_public_id, fiscal_year_label, year_start, year_end, year_status,
           ertrag_rappen, aufwand_rappen
    FROM public.v_assistant_finance_year
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND (CAST(:year AS uuid) IS NULL OR fiscal_year_public_id = CAST(:year AS uuid))
    ORDER BY book_name, year_start DESC, fiscal_year_label
    """
)

_OPEN_SQL = text(
    """
    SELECT book_public_id, book_name, currency, metric, ref_public_id, label, item_count, sum_rappen
    FROM public.v_assistant_finance_open
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND (CAST(:metric AS text) IS NULL OR metric = CAST(:metric AS text))
    ORDER BY book_name, metric, label NULLS FIRST
    """
)


def finance_year(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None,
                 year: uuid.UUID | None = None) -> list[YearRow]:
    """Erfolgsrechnung je (Buch, Geschäftsjahr). ``ctx`` dokumentiert die Werkzeug-Rolle; die Sicht
    scopt selbst auf den gebundenen Mandanten."""
    rows = db.execute(_YEAR_SQL, {"book": book, "year": year}).mappings().all()
    return [
        YearRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            fiscal_year_public_id=row["fiscal_year_public_id"], fiscal_year_label=row["fiscal_year_label"],
            year_start=row["year_start"].isoformat(), year_end=row["year_end"].isoformat(),
            year_status=row["year_status"], ertrag_rappen=int(row["ertrag_rappen"]),
            aufwand_rappen=int(row["aufwand_rappen"]),
        )
        for row in rows
    ]


def finance_open(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None,
                 metric: str | None = None) -> list[OpenRow]:
    """Aktuelle Kennzahlen je Buch (Lang-Format). ``metric`` begrenzt auf eine Kennzahl."""
    rows = db.execute(_OPEN_SQL, {"book": book, "metric": metric}).mappings().all()
    return [
        OpenRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            metric=row["metric"], ref_public_id=row["ref_public_id"], label=row["label"],
            item_count=int(row["item_count"]), sum_rappen=None if row["sum_rappen"] is None else int(row["sum_rappen"]),
        )
        for row in rows
    ]


# --- MWST je Satz und Monat (1.19 MW2, Sicht v_assistant_finance_vat aus Migration 2060) ------------------------

@dataclass(frozen=True)
class VatRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    month: str  # JJJJ-MM-01
    rate_bp: int | None
    invoiced_net_rappen: int
    invoiced_vat_rappen: int
    credited_net_rappen: int
    credited_vat_rappen: int
    invoice_count: int


_VAT_SQL = text(
    """
    SELECT book_public_id, book_name, currency, month, rate_bp, invoiced_net_rappen, invoiced_vat_rappen,
           credited_net_rappen, credited_vat_rappen, invoice_count
    FROM public.v_assistant_finance_vat
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND month >= CAST(:month_from AS date) AND month <= CAST(:month_to AS date)
    ORDER BY book_name, month, rate_bp DESC NULLS LAST
    """
)


def finance_vat(db: Session, ctx: ToolContext, *, book: uuid.UUID | None, month_from, month_to) -> list[VatRow]:
    """MWST je (Buch, Monat, Satz) im Monatsbereich [``month_from``, ``month_to``] (je erster Tag des Monats). Die
    Sicht scopt selbst auf den gebundenen Mandanten; nur Aggregate, keine Rechnungen/Personen."""
    rows = db.execute(_VAT_SQL, {"book": book, "month_from": month_from, "month_to": month_to}).mappings().all()
    return [
        VatRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            month=row["month"].isoformat(), rate_bp=None if row["rate_bp"] is None else int(row["rate_bp"]),
            invoiced_net_rappen=int(row["invoiced_net_rappen"]), invoiced_vat_rappen=int(row["invoiced_vat_rappen"]),
            credited_net_rappen=int(row["credited_net_rappen"]), credited_vat_rappen=int(row["credited_vat_rappen"]),
            invoice_count=int(row["invoice_count"]),
        )
        for row in rows
    ]


# --- Lieferantenrechnungen (1.19 GP6, Sicht v_assistant_finance_payables aus Migration 2100) --------------------

@dataclass(frozen=True)
class PayablesRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    metric: str  # payables_open | payables_overdue | payables_due_week | payables_to_approve
    item_count: int
    sum_rappen: int


_PAYABLES_SQL = text(
    """
    SELECT book_public_id, book_name, currency, metric, item_count, sum_rappen
    FROM public.v_assistant_finance_payables
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
    ORDER BY book_name, metric
    """
)


def finance_payables(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None) -> list[PayablesRow]:
    """Offene Posten Kreditoren je Buch (nur Anzahl und Summe). Die Sicht scopt selbst auf den gebundenen Mandanten."""
    rows = db.execute(_PAYABLES_SQL, {"book": book}).mappings().all()
    return [
        PayablesRow(book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
                    metric=row["metric"], item_count=int(row["item_count"]), sum_rappen=int(row["sum_rappen"]))
        for row in rows
    ]


# --- Lieferantenrechnungen einzeln (1.19, Sichten aus Migration 2160) ---------------------------------------------

# Status der Rechnung -> Gruppe des Filters (wie die Filter der Liste in der App, ``finance_supplier_invoices._FILTERS``)
SUPPLIER_OPEN_STATUSES: tuple[str, ...] = ("open", "partially_paid")
# Höchstens so viele Rechnungen je Abfrage (Summen und Anzahlen über alle Treffer; eine Organisation hat weit weniger)
MAX_SUPPLIER_ROWS = 5000


@dataclass(frozen=True)
class SupplierInvoiceRow:
    public_id: uuid.UUID
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    status: str
    approved: bool
    partner_id: int
    partner_public_id: uuid.UUID
    invoice_date: date | None
    due_date: date | None
    cancelled_on: date | None
    total_rappen: int
    vat_rappen: int
    paid_rappen: int
    money_rappen: int
    discount_rappen: int
    write_off_rappen: int
    last_paid_on: date | None
    discount_bp: int | None
    discount_until: date | None
    in_payment_order: bool

    @property
    def open_rappen(self) -> int:
        """Offen wie in der App (``supplier_invoice_service.open_rappen``; Entwurf: ganzer Betrag, Storno: 0)."""
        if self.status == "cancelled":
            return 0
        if self.status == "draft":
            return self.total_rappen
        return self.total_rappen - self.paid_rappen

    def discount_available(self, today: date) -> int:
        """Skonto, das heute noch gilt - dieselbe Regel wie ``supplier_invoice_service.skonto_for`` (nur offen, noch
        nichts bezahlt oder gemindert, spätestens am letzten Skonto-Tag), Betrag aus ``supplier_invoice_math``."""
        from app.services import supplier_invoice_math

        if self.discount_bp is None or self.discount_until is None or today > self.discount_until:
            return 0
        if self.status != "open" or self.paid_rappen != 0:
            return 0
        return supplier_invoice_math.discount_rappen(self.total_rappen, self.discount_bp)


_SUPPLIER_SQL = text(
    """
    SELECT public_id, book_public_id, book_name, currency, status, approved, partner_id, partner_public_id,
           invoice_date, due_date, cancelled_on, total_rappen, vat_rappen, paid_rappen, money_rappen, discount_rappen,
           write_off_rappen, last_paid_on, discount_bp, discount_until, in_payment_order
    FROM public.v_assistant_supplier_invoice
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND (CAST(:partner AS uuid) IS NULL OR partner_public_id = CAST(:partner AS uuid))
      AND (CAST(:invoice AS uuid) IS NULL OR public_id = CAST(:invoice AS uuid))
      AND status = ANY(CAST(:statuses AS text[]))
    ORDER BY due_date ASC NULLS LAST, invoice_id DESC
    LIMIT :max_rows
    """
)


def supplier_invoices(db: Session, ctx: ToolContext, *, statuses: tuple[str, ...], book: uuid.UUID | None = None,
                      partner: uuid.UUID | None = None, invoice: uuid.UUID | None = None) -> list[SupplierInvoiceRow]:
    """Lieferantenrechnungen mit diesen Status (nach Fälligkeit, wie die Liste der App). Die Sicht scopt selbst auf den
    gebundenen Mandanten und liefert keine Namen, Adressen, IBAN, Nummern oder Referenzen."""
    rows = db.execute(_SUPPLIER_SQL, {"book": book, "partner": partner, "invoice": invoice, "statuses": list(statuses),
                                      "max_rows": MAX_SUPPLIER_ROWS}).mappings().all()
    return [
        SupplierInvoiceRow(
            public_id=row["public_id"], book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            status=row["status"], approved=bool(row["approved"]), partner_id=int(row["partner_id"]),
            partner_public_id=row["partner_public_id"], invoice_date=row["invoice_date"], due_date=row["due_date"],
            cancelled_on=row["cancelled_on"], total_rappen=int(row["total_rappen"]), vat_rappen=int(row["vat_rappen"]),
            paid_rappen=int(row["paid_rappen"]), money_rappen=int(row["money_rappen"]), discount_rappen=int(row["discount_rappen"]),
            write_off_rappen=int(row["write_off_rappen"]), last_paid_on=row["last_paid_on"],
            discount_bp=None if row["discount_bp"] is None else int(row["discount_bp"]), discount_until=row["discount_until"],
            in_payment_order=bool(row["in_payment_order"]),
        )
        for row in rows
    ]


@dataclass(frozen=True)
class SupplierPaymentRow:
    paid_on: date
    kind: str  # payment | discount | write_off
    amount_rappen: int
    is_reversal: bool


_SUPPLIER_PAYMENT_SQL = text(
    """
    SELECT paid_on, kind, amount_rappen, is_reversal
    FROM public.v_assistant_supplier_invoice_payment
    WHERE invoice_public_id = CAST(:invoice AS uuid)
    ORDER BY paid_on, payment_id
    LIMIT 200
    """
)


def supplier_invoice_payments(db: Session, ctx: ToolContext, invoice: uuid.UUID) -> list[SupplierPaymentRow]:
    """Zahlungen, Skonto, Abschreibungen und Rückbuchungen einer Rechnung (Datum, Art, Betrag; ohne Geldkonto)."""
    rows = db.execute(_SUPPLIER_PAYMENT_SQL, {"invoice": invoice}).mappings().all()
    return [SupplierPaymentRow(paid_on=row["paid_on"], kind=row["kind"], amount_rappen=int(row["amount_rappen"]),
                               is_reversal=bool(row["is_reversal"])) for row in rows]


@dataclass(frozen=True)
class InputVatRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    rate_bp: int
    captured_vat_rappen: int
    reduced_vat_rappen: int


_INPUT_VAT_SQL = text(
    """
    SELECT book_public_id, book_name, currency, rate_bp, captured_vat_rappen, reduced_vat_rappen
    FROM public.v_assistant_finance_input_vat
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND month >= CAST(:month_from AS date) AND month <= CAST(:month_to AS date)
    ORDER BY book_name, month, rate_bp DESC
    """
)


def finance_input_vat(db: Session, ctx: ToolContext, *, book: uuid.UUID | None, month_from, month_to) -> list[InputVatRow]:
    """Vorsteuer je (Buch, Monat, Satz) aus Lieferantenrechnungen im Monatsbereich (Regel wie
    ``supplier_invoice_service.input_vat_report``). Nur Aggregate."""
    rows = db.execute(_INPUT_VAT_SQL, {"book": book, "month_from": month_from, "month_to": month_to}).mappings().all()
    return [InputVatRow(book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
                        rate_bp=int(row["rate_bp"]), captured_vat_rappen=int(row["captured_vat_rappen"]),
                        reduced_vat_rappen=int(row["reduced_vat_rappen"])) for row in rows]
