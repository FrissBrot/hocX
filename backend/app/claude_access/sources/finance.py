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


_VAT_SETTLED_SQL = text(
    """
    SELECT book_public_id, book_name, currency, vat_settled_until
    FROM public.v_assistant_finance_vat_settled
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
    """
)


def finance_vat_settled(db: Session, ctx: ToolContext, *, book: uuid.UUID | None) -> dict[uuid.UUID, tuple[str, str, str]]:
    """«MWST abgerechnet bis» je Buch (Sicht ``v_assistant_finance_vat_settled``, Migration 2230; nur Bücher mit Datum):
    Buch-ID → (Name, Währung, Datum JJJJ-MM-TT)."""
    rows = db.execute(_VAT_SETTLED_SQL, {"book": book}).mappings().all()
    return {row["book_public_id"]: (row["book_name"], row["currency"], row["vat_settled_until"].isoformat()) for row in rows}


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
    vat_date: date | None = None  # MWST-Datum (2260)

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
           write_off_rappen, last_paid_on, discount_bp, discount_until, in_payment_order, vat_date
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
            in_payment_order=bool(row["in_payment_order"]), vat_date=row["vat_date"],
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


# --- Geschäftspartner, Zahler, offene Forderungen (1.19, Sichten aus Migration 2170) -----------------------------

MAX_PARTNER_ROWS = 5000


@dataclass(frozen=True)
class PartnerRow:
    partner_id: int
    public_id: uuid.UUID
    kind: str  # person | organization
    is_member: bool
    member_user_id: int | None
    status: str  # active | archived
    anonymized: bool
    roles: tuple[str, ...]


_PARTNER_SQL = text(
    """
    SELECT partner_id, public_id, kind, is_member, member_user_id, status, anonymized, roles
    FROM public.v_assistant_business_partner
    WHERE (CAST(:partner AS bigint) IS NULL OR partner_id = CAST(:partner AS bigint))
      AND (CAST(:public_id AS uuid) IS NULL OR public_id = CAST(:public_id AS uuid))
      AND (CAST(:role AS text) IS NULL OR CAST(:role AS text) = ANY(roles))
      AND (CAST(:include_archived AS boolean) OR status = 'active')
    ORDER BY partner_id
    LIMIT :max_rows
    """
)


def business_partners(db: Session, ctx: ToolContext, *, partner_id: int | None = None, public_id: uuid.UUID | None = None,
                      role: str | None = None, include_archived: bool = False) -> list[PartnerRow]:
    """Geschäftspartner des gebundenen Mandanten ohne Namen, Adressen, E-Mail, IBAN oder Notizen (nur Art, Rollen,
    Status); den Namen setzt das Werkzeug als ANON-Platzhalter."""
    rows = db.execute(_PARTNER_SQL, {"partner": partner_id, "public_id": public_id, "role": role,
                                     "include_archived": include_archived, "max_rows": MAX_PARTNER_ROWS}).mappings().all()
    return [PartnerRow(partner_id=int(row["partner_id"]), public_id=row["public_id"], kind=row["kind"], is_member=bool(row["is_member"]),
                       member_user_id=None if row["member_user_id"] is None else int(row["member_user_id"]), status=row["status"],
                       anonymized=bool(row["anonymized"]), roles=tuple(row["roles"] or ())) for row in rows]


@dataclass(frozen=True)
class PayerLinkRow:
    partner_id: int
    member_user_id: int
    status: str  # suggested | confirmed | ended
    valid_from: date | None
    valid_to: date | None


_PAYER_SQL = text(
    """
    SELECT partner_id, member_user_id, status, valid_from, valid_to
    FROM public.v_assistant_partner_payer_link
    WHERE (CAST(:partners AS bigint[]) IS NULL OR partner_id = ANY(CAST(:partners AS bigint[])))
      AND (CAST(:member AS bigint) IS NULL OR member_user_id = CAST(:member AS bigint))
    ORDER BY link_id DESC
    LIMIT 2000
    """
)


def payer_links(db: Session, ctx: ToolContext, *, partner_ids: list[int] | None = None,
                member_user_id: int | None = None) -> list[PayerLinkRow]:
    """Zahler-Zuordnungen (ohne abgelehnte) dieser Partner bzw. eines Mitglieds."""
    rows = db.execute(_PAYER_SQL, {"partners": partner_ids, "member": member_user_id}).mappings().all()
    return [PayerLinkRow(partner_id=int(row["partner_id"]), member_user_id=int(row["member_user_id"]), status=row["status"],
                         valid_from=row["valid_from"], valid_to=row["valid_to"]) for row in rows]


@dataclass(frozen=True)
class PartnerOpenRow:
    partner_id: int
    currency: str
    open_count: int
    open_rappen: int
    overdue_count: int
    overdue_rappen: int
    # davon offene Mahngebühren (1.19 M2; Lieferantenrechnungen: immer 0)
    fees_open_rappen: int = 0


# Offene Kundenrechnungen je Partner und Währung (Total − bezahlt + offene Mahngebühren, gestellt/teilbezahlt), überfällig =
# fällig vor heute
_RECEIVABLE_SQL = text(
    """
    SELECT partner_id, currency, COUNT(*) AS open_count, COALESCE(SUM(open_rappen), 0) AS open_rappen,
           COUNT(*) FILTER (WHERE due_date < CAST(:today AS date)) AS overdue_count,
           COALESCE(SUM(open_rappen) FILTER (WHERE due_date < CAST(:today AS date)), 0) AS overdue_rappen,
           COALESCE(SUM(fees_open_rappen), 0) AS fees_open_rappen
    FROM public.v_assistant_partner_receivable
    WHERE (CAST(:partners AS bigint[]) IS NULL OR partner_id = ANY(CAST(:partners AS bigint[])))
    GROUP BY partner_id, currency
    """
)
# Offene Lieferantenrechnungen je Partner und Währung (wie SupplierInvoiceRow.open_rappen für offen/teilbezahlt)
_PAYABLE_BY_PARTNER_SQL = text(
    """
    SELECT partner_id, currency, COUNT(*) AS open_count, COALESCE(SUM(total_rappen - paid_rappen), 0) AS open_rappen,
           COUNT(*) FILTER (WHERE due_date < CAST(:today AS date)) AS overdue_count,
           COALESCE(SUM(total_rappen - paid_rappen) FILTER (WHERE due_date < CAST(:today AS date)), 0) AS overdue_rappen
    FROM public.v_assistant_supplier_invoice
    WHERE status IN ('open', 'partially_paid')
      AND (CAST(:partners AS bigint[]) IS NULL OR partner_id = ANY(CAST(:partners AS bigint[])))
    GROUP BY partner_id, currency
    """
)


def _open_rows(db: Session, sql, partner_ids: list[int] | None, today: date) -> list[PartnerOpenRow]:
    rows = db.execute(sql, {"partners": partner_ids, "today": today}).mappings().all()
    return [PartnerOpenRow(partner_id=int(row["partner_id"]), currency=row["currency"], open_count=int(row["open_count"]),
                           open_rappen=int(row["open_rappen"]), overdue_count=int(row["overdue_count"]),
                           overdue_rappen=int(row["overdue_rappen"]),
                           fees_open_rappen=int(row.get("fees_open_rappen") or 0)) for row in rows]


def partner_receivables(db: Session, ctx: ToolContext, partner_ids: list[int] | None, today: date) -> list[PartnerOpenRow]:
    """Offene Kundenrechnungen je Partner und Währung (Summen in der Datenbank, ohne Obergrenze; None = alle Partner)."""
    return _open_rows(db, _RECEIVABLE_SQL, partner_ids, today)


_WRITE_OFF_BY_PARTNER_SQL = text(
    """
    SELECT partner_id, currency, invoice_count, written_off_rappen
    FROM public.v_assistant_partner_write_off
    WHERE (CAST(:partners AS bigint[]) IS NULL OR partner_id = ANY(CAST(:partners AS bigint[])))
    """
)


@dataclass(frozen=True)
class PartnerWriteOffRow:
    partner_id: int
    currency: str
    invoice_count: int
    written_off_rappen: int


def partner_write_offs(db: Session, ctx: ToolContext, partner_ids: list[int] | None) -> list[PartnerWriteOffRow]:
    """Als Verlust ausgebuchte Kundenrechnungen je Partner und Währung (1.19 M7, Sicht aus Migration 2320)."""
    rows = db.execute(_WRITE_OFF_BY_PARTNER_SQL, {"partners": partner_ids}).mappings().all()
    return [PartnerWriteOffRow(partner_id=int(r["partner_id"]), currency=r["currency"], invoice_count=int(r["invoice_count"]),
                               written_off_rappen=int(r["written_off_rappen"])) for r in rows]


@dataclass(frozen=True)
class CreditRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    metric: str  # credit_open | credit_refund_pending
    item_count: int
    sum_rappen: int


_CREDIT_SQL = text(
    """
    SELECT book_public_id, book_name, currency, metric, item_count, sum_rappen
    FROM public.v_assistant_finance_credit
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
    ORDER BY book_name, metric
    """
)


def finance_credits(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None) -> list[CreditRow]:
    """Offene bzw. zur Rückzahlung vorgesehene Guthaben je Buch (1.19 Ü, Sicht aus Migration 2330) - nur Summen."""
    rows = db.execute(_CREDIT_SQL, {"book": book}).mappings().all()
    return [CreditRow(book_public_id=r["book_public_id"], book_name=r["book_name"], currency=r["currency"], metric=r["metric"],
                      item_count=int(r["item_count"]), sum_rappen=int(r["sum_rappen"])) for r in rows]


_CREDIT_BY_PARTNER_SQL = text(
    """
    SELECT partner_id, currency, item_count, credit_rappen
    FROM public.v_assistant_partner_credit
    WHERE (CAST(:partners AS bigint[]) IS NULL OR partner_id = ANY(CAST(:partners AS bigint[])))
    """
)


def partner_credits(db: Session, ctx: ToolContext, partner_ids: list[int] | None) -> list[tuple[int, str, int, int]]:
    """Guthaben je Partner und Währung: (partner_id, Währung, Anzahl, Summe)."""
    rows = db.execute(_CREDIT_BY_PARTNER_SQL, {"partners": partner_ids}).mappings().all()
    return [(int(r["partner_id"]), r["currency"], int(r["item_count"]), int(r["credit_rappen"])) for r in rows]


def partner_payables(db: Session, ctx: ToolContext, partner_ids: list[int] | None, today: date) -> list[PartnerOpenRow]:
    """Offene Lieferantenrechnungen je Partner und Währung (nicht archivierte Bücher, wie finance_payables)."""
    return _open_rows(db, _PAYABLE_BY_PARTNER_SQL, partner_ids, today)


# --- Konsolidierte Erfolgsrechnung (1.19 Finanz-Reste C1, Sicht v_assistant_finance_month aus Migration 2280) -----

@dataclass(frozen=True)
class MonthRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    method: str  # double | cashbook
    is_archived: bool
    month: str  # JJJJ-MM-01
    ertrag_rappen: int
    aufwand_rappen: int
    transfer_in_rappen: int


_MONTH_SQL = text(
    """
    SELECT book_public_id, book_name, currency, method, is_archived, month, ertrag_rappen, aufwand_rappen,
           transfer_in_rappen
    FROM public.v_assistant_finance_month
    WHERE month BETWEEN CAST(:month_from AS date) AND CAST(:month_to AS date)
    ORDER BY book_name, book_public_id, month
    """
)


def finance_month(db: Session, ctx: ToolContext, *, month_from: date, month_to: date) -> list[MonthRow]:
    """Ertrag/Aufwand und Innentransfer-Zufluss je (Buch, Monat) im Monatsbereich [``month_from``, ``month_to``] (je
    erster Tag des Monats). Die Sicht scopt selbst auf den gebundenen Mandanten; nur Aggregate."""
    rows = db.execute(_MONTH_SQL, {"month_from": month_from, "month_to": month_to}).mappings().all()
    return [
        MonthRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            method=row["method"], is_archived=bool(row["is_archived"]), month=row["month"].isoformat(),
            ertrag_rappen=int(row["ertrag_rappen"]), aufwand_rappen=int(row["aufwand_rappen"]),
            transfer_in_rappen=int(row["transfer_in_rappen"]),
        )
        for row in rows
    ]



# --- Mahnwesen (1.19 M-a, Sicht v_assistant_finance_dunning aus Migration 2300) ------------------------------------

@dataclass(frozen=True)
class DunningRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    metric: str  # reminders_proposed | reminders_sent (Frist läuft) | blocked | fees_open (1.19 M2) | written_off (M7)
    level: int | None
    item_count: int
    sum_rappen: int


_DUNNING_SQL = text(
    """
    SELECT book_public_id, book_name, currency, metric, level, item_count, sum_rappen
    FROM public.v_assistant_finance_dunning
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
    ORDER BY book_name, metric, level NULLS FIRST
    """
)


def finance_dunning(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None) -> list[DunningRow]:
    rows = db.execute(_DUNNING_SQL, {"book": book}).mappings().all()
    return [
        DunningRow(book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
                   metric=row["metric"], level=None if row["level"] is None else int(row["level"]),
                   item_count=int(row["item_count"]), sum_rappen=int(row["sum_rappen"]))
        for row in rows
    ]


# --- Finanz-Archiv (1.19 B0, Sicht v_assistant_finance_archive aus Migration finance_archive) ---------------------

@dataclass(frozen=True)
class ArchiveRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    batch_public_id: uuid.UUID
    year_label: str
    year_start: date
    year_end: date
    imported_on: date
    category: str
    account_number: str | None
    account_name: str | None
    entry_count: int
    income_rappen: int
    expense_rappen: int
    warning_count: int
    unreadable_count: int


_ARCHIVE_SQL = text(
    """
    SELECT book_public_id, book_name, currency, batch_public_id, year_label, year_start, year_end, imported_on, category,
           account_number, account_name, entry_count, income_rappen, expense_rappen, warning_count, unreadable_count
    FROM public.v_assistant_finance_archive
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
    ORDER BY book_name, book_public_id, year_start, category
    """
)


def finance_archive(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None) -> list[ArchiveRow]:
    """Je (Buch, Archivjahr, Kategorie) Anzahl, Einnahmen, Ausgaben, auffällige/unlesbare Zeilen. Die Sicht scopt selbst
    auf den gebundenen Mandanten; nur Aggregate (keine Einzelzeilen, Texte oder Belegnummern)."""
    rows = db.execute(_ARCHIVE_SQL, {"book": book}).mappings().all()
    return [
        ArchiveRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            batch_public_id=row["batch_public_id"], year_label=row["year_label"], year_start=row["year_start"],
            year_end=row["year_end"], imported_on=row["imported_on"], category=row["category"] or "",
            account_number=row["account_number"], account_name=row["account_name"], entry_count=int(row["entry_count"]),
            income_rappen=int(row["income_rappen"]), expense_rappen=int(row["expense_rappen"]),
            warning_count=int(row["warning_count"]), unreadable_count=int(row["unreadable_count"]),
        )
        for row in rows
    ]


# --- Auslagen (1.20 K13, Sicht v_assistant_expense_claim aus Migration 3030) -------------------------------------

@dataclass(frozen=True)
class ExpenseClaimRow:
    status: str
    paid: bool
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    total_rappen: int
    line_count: int
    submitted_on: date | None
    decided_on: date | None
    project_public_id: uuid.UUID | None
    requested_by: int | None


_EXPENSE_SQL = text(
    """
    SELECT status, COALESCE(paid, false) AS paid, book_public_id, book_name, currency, total_rappen, line_count,
           submitted_on, decided_on, project_public_id, requested_by
    FROM public.v_assistant_expense_claim
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND (CAST(:project AS uuid) IS NULL OR project_public_id = CAST(:project AS uuid))
    ORDER BY submitted_on NULLS LAST
    LIMIT 5000
    """
)


def expense_claims(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None, project: uuid.UUID | None = None) -> list[ExpenseClaimRow]:
    """Eingereichte Auslagen (ohne Entwürfe, Texte, Belege, IBAN). Die Sicht scopt selbst auf den gebundenen Mandanten."""
    rows = db.execute(_EXPENSE_SQL, {"book": book, "project": project}).mappings().all()
    return [ExpenseClaimRow(**{key: row[key] for key in ExpenseClaimRow.__dataclass_fields__}) for row in rows]
