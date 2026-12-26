"""Einfacher MWST-Ausweis auf Kundenrechnungen (1.19 MW).

Entscheid Nutzer 22.12.2026: Satz je Position, Total, MWST-Nummer, Buchung auf EIN Steuerkonto je Buch -
**keine MWST-Abrechnung** (die Abrechnung mit der ESTV macht die Organisation weiterhin selbst). Preise werden
exklusive MWST (netto) erfasst; die Steuer rechnet ``invoice_math.vat_breakdown`` je Satz auf das Netto-Total und
rundet an EINER Stelle (``invoice_math.vat_amount_rappen``, Schritt je Buch 1 oder 5 Rappen).

* Einstellungen je Buch (wie QR-IBAN/Präfix): MWST-pflichtig, MWST-Nummer (UID mit Prüfziffer, eCH-0097), Steuerkonto
  (Passivkonto des Buchs; ohne Auswahl legt hocX «Geschuldete MWST» an), Rundung, Steuersätze mit «gültig ab».
* Sätze sind Daten, keine Konstanten: ``RATE_SUGGESTIONS`` sind nur Vorschläge (CH ab 1.1.2024) für «Vorschläge
  übernehmen»; die Organisation pflegt ihre Sätze selbst (Satzwechsel = neue Zeile mit neuem «gültig ab»).
* Eine Rechnung ist MWST-Rechnung, wenn ihr Buch beim Speichern/Ausstellen MWST-pflichtig ist. Beim Ausstellen wird
  alles mit dem Rechnungsdatum neu gerechnet und eingefroren (HX006). Bücher ohne MWST: nichts ändert sich.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Date, func, select
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, FinanceVatRate, Invoice, InvoiceLine, LedgerAccount
from app.services import invoice_math, public_id_service


class VatError(ValueError):
    """Fachlicher Fehler (Route: 422). ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RateSuggestion:
    code: str
    rate_bp: int
    valid_from: date


# Vorschläge (keine harten Sätze): Schweizer Sätze seit 1.1.2024 (ESTV «MWST-Sätze»: Normalsatz 8.1 %,
# reduzierter Satz 2.6 %, Sondersatz Beherbergung 3.8 %). Bezeichnungen übersetzt das Frontend.
RATE_SUGGESTIONS: tuple[RateSuggestion, ...] = (
    RateSuggestion("normal", 810, date(2024, 1, 1)),
    RateSuggestion("reduced", 260, date(2024, 1, 1)),
    RateSuggestion("accommodation", 380, date(2024, 1, 1)),
)

MAX_RATES = 50
VAT_ACCOUNT_TEMPLATE_KEY = "vat_payable"
_VAT_ACCOUNT_NUMBERS = ("220", "2200", "2201", "2202")
_CODE_RE = re.compile(r"^[a-z0-9_]{1,32}$")
# Eingabe: «CHE-123.456.789 MWST», «CHE123456789», «che 123 456 789 tva» … (Zusatz MWST/TVA/IVA/VAT optional)
_VAT_INPUT_RE = re.compile(r"^CHE[-\s.]*(\d{3})[\s.]*(\d{3})[\s.]*(\d{3})\s*(MWST|TVA|IVA|VAT)?$")
# Gedruckter Zusatz je Sprache (ESTV: «MWST», «TVA», «IVA»; englische Rechnungen «MWST»)
VAT_SUFFIX = {"de": "MWST", "fr": "TVA", "it": "IVA", "en": "MWST"}  # ESTV kennt nur MWST/TVA/IVA


def normalize_vat_number(raw: str | None) -> str | None:
    """MWST-Nummer prüfen und einheitlich speichern (``CHE-123.456.789 MWST``). Leer = None.
    Prüft das Format und die UID-Prüfziffer (Modulo 11); sonst ``VatError('vat_number_invalid')``."""
    value = (raw or "").strip().upper()
    if not value:
        return None
    match = _VAT_INPUT_RE.match(value)
    if match is None:
        raise VatError("MWST-Nummer im Format CHE-123.456.789 MWST.", code="vat_number_invalid")
    digits = "".join(match.group(i) for i in (1, 2, 3))
    if not invoice_math.uid_check_digit_ok(digits):
        raise VatError("Die Prüfziffer der MWST-Nummer stimmt nicht.", code="vat_number_invalid")
    return f"CHE-{digits[0:3]}.{digits[3:6]}.{digits[6:9]} MWST"


def vat_number_for_language(vat_number: str, language: str | None) -> str:
    """Gedruckte Form der Nummer in der Sprache der Rechnung (Zusatz MWST/TVA/IVA/VAT)."""
    base = vat_number.removesuffix(" MWST")
    return f"{base} {VAT_SUFFIX.get((language or 'de')[:2], 'MWST')}"


# --- Sätze -------------------------------------------------------------------------------------

def rates_of(db: Session, book_id: int) -> list[FinanceVatRate]:
    return list(db.scalars(
        select(FinanceVatRate).where(FinanceVatRate.book_id == book_id)
        .order_by(FinanceVatRate.code, FinanceVatRate.valid_from)
    ))


def rate_for(db: Session, book_id: int, code: str, on_date: date) -> FinanceVatRate | None:
    """Der am ``on_date`` gültige Satz eines Codes (jüngstes ``valid_from`` <= Datum)."""
    return db.scalar(
        select(FinanceVatRate)
        .where(FinanceVatRate.book_id == book_id, FinanceVatRate.code == code, FinanceVatRate.valid_from <= on_date)
        .order_by(FinanceVatRate.valid_from.desc())
        .limit(1)
    )


def current_rates(db: Session, book_id: int, on_date: date) -> list[FinanceVatRate]:
    """Je Code der am Datum gültige Satz (für die Auswahl im Editor); Codes ohne gültigen Satz fehlen."""
    out: dict[str, FinanceVatRate] = {}
    for rate in rates_of(db, book_id):
        if rate.valid_from <= on_date:
            out[rate.code] = rate  # aufsteigend sortiert: der letzte gültige gewinnt
    return sorted(out.values(), key=lambda r: (-r.rate_bp, r.code))


def _validate_rates(rates: list[dict]) -> list[dict]:
    if len(rates) > MAX_RATES:
        raise VatError("Zu viele Steuersätze.", code="vat_rates_too_many")
    seen: set[tuple[str, date]] = set()
    labels: dict[str, str] = {}
    clean: list[dict] = []
    for raw in rates:
        code = (raw.get("code") or "").strip().lower()
        label = (raw.get("label") or "").strip()
        rate_bp = raw.get("rate_bp")
        valid_from = raw.get("valid_from")
        if not _CODE_RE.match(code):
            raise VatError("Ungültiger Code eines Steuersatzes.", code="vat_rate_code_invalid")
        if not label or len(label) > 60:
            raise VatError("Bezeichnung des Steuersatzes fehlt oder ist zu lang.", code="vat_rate_label_invalid")
        if type(rate_bp) is not int or not 0 <= rate_bp <= invoice_math.VAT_RATE_BP_MAX:
            raise VatError("Steuersatz zwischen 0 und 100 %.", code="vat_rate_invalid")
        if not isinstance(valid_from, date):
            raise VatError("«Gültig ab» fehlt.", code="vat_rate_valid_from")
        if (code, valid_from) in seen:
            raise VatError("Derselbe Satz ist zweimal mit gleichem «gültig ab» erfasst.", code="vat_rate_duplicate")
        seen.add((code, valid_from))
        labels.setdefault(code, label)
        clean.append({"code": code, "label": label, "rate_bp": rate_bp, "valid_from": valid_from})
    return clean


# --- Steuerkonto -------------------------------------------------------------------------------

def _valid_vat_account(account: LedgerAccount | None, book_id: int) -> bool:
    return (
        account is not None and account.book_id == book_id and account.kind == "liability"
        and not account.is_group and account.finance_account_id is None and not account.is_archived
    )


def ensure_vat_account(db: Session, book: FinanceBook) -> LedgerAccount:
    """Steuerkonto «Geschuldete MWST» des Buchs (Vorlagen-Konto ``vat_payable``, Passivkonto). Besteht es schon,
    wird es wiederverwendet; sonst angelegt (unter der Gruppe «Passiven», falls das Buch einen Kontenrahmen hat;
    Nummer 220 bzw. die nächste freie). Ändert keine bestehenden Konten."""
    from app.services import ledger_service

    existing = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == VAT_ACCOUNT_TEMPLATE_KEY)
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
    number = next((n for n in _VAT_ACCOUNT_NUMBERS if n not in used), None)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "liability")
    ) or 0
    account = LedgerAccount(
        tenant_id=book.tenant_id, book_id=book.id, kind="liability", name=None, number=number,
        template_key=VAT_ACCOUNT_TEMPLATE_KEY, sort_index=int(max_sort) + 1,
        parent_id=ledger_service.template_group_id(db, book.id, "liability"),
    )
    db.add(account)
    db.flush()
    return account


# --- Einstellungen -----------------------------------------------------------------------------

def save_settings(
    db: Session, book: FinanceBook, *, enabled: bool, vat_number: str | None, vat_account_public_id: uuid.UUID | None,
    rounding_rappen: int, rates: list[dict], actor_user_id: int | None,
) -> FinanceBook:
    """MWST-Einstellungen eines Buchs speichern (alles oder nichts). Die Sätze werden als Ganzes ersetzt; ausgestellte
    Rechnungen tragen ihre Sätze als Schnappschuss und ändern sich nicht."""
    if rounding_rappen not in invoice_math.VAT_ROUNDING_STEPS:
        raise VatError("Rundung auf 1 oder 5 Rappen.", code="vat_rounding_invalid")
    number = normalize_vat_number(vat_number)
    clean_rates = _validate_rates(rates)
    account: LedgerAccount | None = None
    if vat_account_public_id is not None:
        account = public_id_service.get_by_public_id(db, LedgerAccount, vat_account_public_id, tenant_id=book.tenant_id)
        if not _valid_vat_account(account, book.id):
            raise VatError("Steuerkonto: ein Passivkonto dieses Buchs wählen.", code="vat_account_invalid")
    if enabled:
        if number is None:
            raise VatError("Für den MWST-Ausweis ist die MWST-Nummer nötig.", code="vat_number_required")
        if not clean_rates:
            raise VatError("Mindestens ein Steuersatz nötig.", code="vat_rates_required")
        if account is None:
            current = db.get(LedgerAccount, book.vat_account_id) if book.vat_account_id else None
            account = current if _valid_vat_account(current, book.id) else ensure_vat_account(db, book)
    book.vat_number = number
    if account is not None:
        book.vat_account_id = account.id
    book.vat_rounding_rappen = rounding_rappen
    book.vat_enabled = enabled
    book.updated_by = actor_user_id
    for existing in rates_of(db, book.id):
        db.delete(existing)
    db.flush()
    for rate in clean_rates:
        db.add(FinanceVatRate(tenant_id=book.tenant_id, book_id=book.id, created_by=actor_user_id, **rate))
    db.flush()
    return book


# --- Rechnung: Sätze anwenden ------------------------------------------------------------------

class InvoiceVatError(VatError):
    """Fehler beim Anwenden der Sätze auf eine Rechnung (wird in der Route wie ``InvoiceError`` behandelt)."""


def set_settled_until(db: Session, book: FinanceBook, value: date | None, *, today: date) -> tuple[date | None, date | None]:
    """«MWST abgerechnet bis» setzen (2230). Nicht in der Zukunft, nur für Bücher mit MWST (pflichtig oder mit
    MWST-Rechnungen). Gibt (vorher, nachher) zurück; ob es eine Lockerung ist (früheres Datum oder aufheben), prüft die
    Route vorher (``is_lowering``) für die frische Bestätigung."""
    from app.services import fiscal_year_service

    # Exklusive Sperre je Buch (wie der Jahresabschluss): der Trigger hocx_vat_settled_guard wartet darauf, damit kein
    # paralleler Beleg mit dem alten Stand durchrutscht
    fiscal_year_service._lock(db, book.id)
    db.refresh(book, ["vat_settled_until"])
    before = book.vat_settled_until
    if value is not None:
        if value > today:
            raise VatError("«MWST abgerechnet bis» darf nicht in der Zukunft liegen.", code="vat_settled_future")
        if value < date(2000, 1, 1):
            raise VatError("Datum ungültig.", code="vat_settled_invalid")
        if value != before and not book_has_vat(db, book):
            raise VatError("Nur für Bücher mit MWST.", code="vat_settled_requires_vat")
    book.vat_settled_until = value
    db.flush()
    return before, value


def is_lowering(before: date | None, after: date | None) -> bool:
    """Lockerung der Sperre: früheres Datum oder aufheben (braucht eine frische Bestätigung wie das Wiedereröffnen)."""
    return before is not None and (after is None or after < before)


def resolve_line_codes(db: Session, book: FinanceBook, codes: list[str | None]) -> None:
    """Prüft beim Speichern eines Entwurfs die gewählten Codes (ohne MWST-Pflicht: keiner erlaubt)."""
    chosen = {c for c in codes if c}
    if not chosen:
        return
    if not book.vat_enabled:
        raise InvoiceVatError("Dieses Buch weist keine MWST aus.", code="vat_not_enabled")
    known = set(db.scalars(select(FinanceVatRate.code).where(FinanceVatRate.book_id == book.id)))
    if chosen - known:
        raise InvoiceVatError("Steuersatz nicht gefunden.", code="vat_rate_not_found")


def apply_to_invoice(db: Session, invoice: Invoice, book: FinanceBook, lines: list[InvoiceLine], on_date: date) -> None:
    """Rechnet die Beträge einer Rechnung im Entwurf neu (beim Speichern mit dem geplanten Datum, beim Ausstellen
    mit dem Rechnungsdatum). Buch ohne MWST: Total = Summe der Positionen + Rundung auf 5 Rappen, MWST-Felder leer.
    Buch mit MWST: Satz je Position aus dem Code (am Leistungs- bzw. Rechnungsdatum gültig), Aufstellung je Satz,
    Total = Netto + Steuer + Rundung auf 5 Rappen."""
    amounts = [int(line.amount_rappen) for line in lines]
    if not book.vat_enabled:
        # Buch inzwischen ohne MWST (Entwurf von früher): gewählte Sätze fallen weg, Preise bleiben (netto = total)
        for line in lines:
            line.vat_code = None
            line.vat_rate_bp = None
        if invoice.vat_number is not None or invoice.vat_breakdown is not None:
            invoice.vat_number = None
            invoice.vat_account_id = None
            invoice.vat_rounding_rappen = None
            invoice.net_rappen = None
            invoice.vat_rappen = None
            invoice.vat_breakdown = None
        # Zahlbetrag auf 5 Rappen auch ohne MWST (Entscheid 23.12.2026, 1.19 MW3): Summe der Positionen + Rundung
        lines_total = invoice_math.invoice_total_rappen(amounts)
        rounding = invoice_math.payable_rounding_rappen(lines_total) if lines_total >= 0 else 0
        invoice.payable_rounding_rappen = rounding
        if rounding == 0:
            invoice.rounding_account_id = None
        invoice.total_rappen = lines_total + rounding
        return
    # Massgebend für den Satz ist der Zeitpunkt der Leistung (Art. 115 MWSTG, Entscheid 23.12.2026): das
    # Leistungsdatum der Rechnung, ohne Angabe das (geplante) Rechnungsdatum.
    rate_date = tax_rate_date(invoice, on_date)
    pairs: list[tuple[int, int | None]] = []
    for line in lines:
        rate_bp: int | None = None
        if line.vat_code is not None:
            rate = rate_for(db, book.id, line.vat_code, rate_date)
            if rate is None:
                raise InvoiceVatError(
                    "Für diesen Steuersatz gilt am Leistungs- bzw. Rechnungsdatum noch kein Satz.", code="vat_rate_not_valid"
                )
            rate_bp = int(rate.rate_bp)
        line.vat_rate_bp = rate_bp
        pairs.append((int(line.amount_rappen), rate_bp))
    db.flush()  # Positionen vor dem Rechnungskopf schreiben (der Trigger prüft beim Ausstellen beide)
    step = int(book.vat_rounding_rappen or invoice_math.DEFAULT_VAT_ROUNDING_RAPPEN)
    summary = invoice_math.vat_breakdown(pairs, step)
    invoice.vat_number = book.vat_number
    invoice.vat_account_id = book.vat_account_id
    invoice.vat_rounding_rappen = step
    invoice.net_rappen = summary["net_rappen"]
    invoice.vat_rappen = summary["vat_rappen"]
    invoice.vat_breakdown = summary["groups"]
    # Zahlbetrag auf 5 Rappen (Entscheid 23.12.2026); die Steuer je Satz bleibt unverändert
    rounding = invoice_math.payable_rounding_rappen(summary["total_rappen"])
    invoice.payable_rounding_rappen = rounding
    if rounding == 0:
        invoice.rounding_account_id = None
    invoice.total_rappen = summary["total_rappen"] + rounding


def tax_rate_date(invoice: Invoice, on_date: date) -> date:
    """Datum, nach dem der Steuersatz gewählt wird: Leistungsdatum, sonst ``on_date`` (Rechnungsdatum)."""
    return invoice.service_date or on_date


ROUNDING_ACCOUNT_TEMPLATE_KEY = "rounding_difference"
_ROUNDING_ACCOUNT_NUMBERS = ("480", "481", "482", "483", "484", "485", "486", "487", "488", "489", "4800")


def ensure_rounding_account(db: Session, book: FinanceBook) -> LedgerAccount:
    """Ertragskonto «Rundungsdifferenzen» des Buchs (Vorlagen-Schlüssel ``rounding_difference``): wird beim ersten
    Ausstellen einer gerundeten MWST-Rechnung angelegt (Nummer 480 bzw. die nächste freie, unter «Ertrag», falls das
    Buch einen Kontenrahmen hat) und danach wiederverwendet. Systemkonto (nicht lösch-/archivierbar)."""
    from app.services import ledger_service

    existing = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == ROUNDING_ACCOUNT_TEMPLATE_KEY)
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
    number = next((n for n in _ROUNDING_ACCOUNT_NUMBERS if n not in used), None)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "income")
    ) or 0
    account = LedgerAccount(
        tenant_id=book.tenant_id, book_id=book.id, kind="income", name=None, number=number,
        template_key=ROUNDING_ACCOUNT_TEMPLATE_KEY, sort_index=int(max_sort) + 1, is_system=True,
        parent_id=ledger_service.template_group_id(db, book.id, "income"),
    )
    db.add(account)
    db.flush()
    return account


def net_by_income(lines: list[InvoiceLine]) -> tuple[list[int], dict[int, int]]:
    """Netto je Ertragskonto in Positionsreihenfolge (Reihenfolge, Summen)."""
    order: list[int] = []
    sums: dict[int, int] = {}
    for line in lines:
        if line.income_account_id not in sums:
            order.append(line.income_account_id)
        sums[line.income_account_id] = sums.get(line.income_account_id, 0) + int(line.amount_rappen)
    return order, sums


# --- Auswertung je Satz und Zeitraum (1.19 MW2) --------------------------------------------------

@dataclass
class VatReportRow:
    rate_bp: int | None  # None = Positionen ohne MWST
    invoiced_net_rappen: int = 0
    invoiced_vat_rappen: int = 0
    credited_net_rappen: int = 0
    credited_vat_rappen: int = 0

    @property
    def net_rappen(self) -> int:
        return self.invoiced_net_rappen - self.credited_net_rappen

    @property
    def vat_rappen(self) -> int:
        return self.invoiced_vat_rappen - self.credited_vat_rappen


@dataclass
class VatReport:
    date_from: date
    date_to: date
    currency: str
    rows: list[VatReportRow]
    invoice_count: int
    credit_count: int

    @property
    def net_rappen(self) -> int:
        return sum(r.net_rappen for r in self.rows)

    @property
    def vat_rappen(self) -> int:
        return sum(r.vat_rappen for r in self.rows)

    @property
    def total_rappen(self) -> int:
        return self.net_rappen + self.vat_rappen


MAX_REPORT_DAYS = 3 * 366


def vat_report(db: Session, book: FinanceBook, date_from: date, date_to: date) -> VatReport:
    """MWST je Satz im Zeitraum (keine MWST-Abrechnung): ausgestellte MWST-Rechnungen nach **Rechnungsdatum**
    (Entstehung der Steuerforderung bei vereinbartem Entgelt, Art. 40 MWSTG; auch später stornierte), abzüglich
    Gutschriften nach Gutschriftsdatum (gespeicherte Aufteilung je Satz) und Stornos nach Stornodatum (volle
    Aufstellung). Beträge aus den eingefrorenen Aufstellungen, keine Neuberechnung. Rundungsdifferenzen des
    Zahlbetrags sind kein Umsatz und fehlen hier. Gleiche Regeln wie die Sicht ``v_assistant_finance_vat``."""
    from app.models.entities import InvoicePayment

    if date_to < date_from:
        raise VatError("Das Ende liegt vor dem Beginn.", code="vat_report_range")
    if (date_to - date_from).days > MAX_REPORT_DAYS:
        raise VatError("Höchstens drei Jahre auf einmal.", code="vat_report_range")
    rows: dict[int | None, VatReportRow] = {}

    def row(rate):
        rate = None if rate is None else int(rate)
        if rate not in rows:
            rows[rate] = VatReportRow(rate_bp=rate)
        return rows[rate]

    base = (Invoice.tenant_id == book.tenant_id, Invoice.book_id == book.id, Invoice.vat_number.is_not(None),
            Invoice.currency == book.currency)
    invoiced = list(db.scalars(select(Invoice).where(
        *base, Invoice.status != "draft", Invoice.issue_date >= date_from, Invoice.issue_date <= date_to,
    )))
    for invoice in invoiced:
        for group in invoice.vat_breakdown or []:
            r = row(group.get("rate_bp"))
            r.invoiced_net_rappen += int(group["net_rappen"])
            r.invoiced_vat_rappen += int(group["vat_rappen"])
    credit_count = 0
    credits = db.execute(
        select(InvoicePayment.vat_breakdown).join(Invoice, Invoice.id == InvoicePayment.invoice_id)
        .where(*base, InvoicePayment.tenant_id == book.tenant_id, InvoicePayment.source.in_(("credit", "write_off")),
               InvoicePayment.vat_breakdown.is_not(None),
               InvoicePayment.paid_on >= date_from, InvoicePayment.paid_on <= date_to)
    ).scalars().all()
    for breakdown in credits:
        credit_count += 1
        for group in breakdown:
            r = row(group.get("rate_bp"))
            r.credited_net_rappen += int(group["net_rappen"])
            r.credited_vat_rappen += int(group["vat_rappen"])
    # Storno nach Stornodatum (Altbestand vor 2060 ohne Datum: Änderungsdatum wie die Sicht)
    cancel_day = func.coalesce(Invoice.cancelled_on, func.cast(Invoice.updated_at, Date))
    cancelled = list(db.scalars(select(Invoice).where(
        *base, Invoice.status == "cancelled", cancel_day >= date_from, cancel_day <= date_to,
    )))
    for invoice in cancelled:
        credit_count += 1
        for group in invoice.vat_breakdown or []:
            r = row(group.get("rate_bp"))
            r.credited_net_rappen += int(group["net_rappen"])
            r.credited_vat_rappen += int(group["vat_rappen"])
    ordered = sorted(rows.values(), key=lambda r: (r.rate_bp is None, -(r.rate_bp or 0)))
    return VatReport(date_from=date_from, date_to=date_to, currency=book.currency, rows=ordered,
                     invoice_count=len(invoiced), credit_count=credit_count)


def book_has_vat(db: Session, book: FinanceBook) -> bool:
    """MWST-Auswertung anbieten: Buch MWST-pflichtig oder mit ausgestellten MWST-Rechnungen (auch nach dem Abschalten)."""
    if book.vat_enabled:
        return True
    return db.scalar(
        select(Invoice.id).where(Invoice.book_id == book.id, Invoice.tenant_id == book.tenant_id,
                                 Invoice.vat_number.is_not(None), Invoice.status != "draft").limit(1)
    ) is not None


# --- Tageslauf: Invarianten prüfen, nie still korrigieren (Qualitätsregel Finanzen 8) ---------

class VatIntegrityError(RuntimeError):
    """Eine MWST-Invariante ist verletzt (darf nie vorkommen). Der Job meldet sie als Fehlschlag (/admin/jobs,
    «Braucht Aufmerksamkeit»); korrigiert wird nichts."""


def check_tenant(db: Session, tenant_id: int) -> int:
    """Zählt Abweichungen der ausgestellten MWST- bzw. gerundeten Rechnungen eines Mandanten (Soll 0):

    1. MWST: Aufstellung neu gerechnet aus den eingefrorenen Positionen (``invoice_math.vat_breakdown``) =
       gespeicherte Aufstellung, Netto und Steuer; ohne MWST: Netto = Summe der Positionen;
    2. Zahlbetrag = Netto + Steuer + Rundung auf 5 Rappen (Rundung neu gerechnet; NULL = Altbestand ohne Rundung),
       Aufteilung jeder Gutschrift auf die Sätze;
    3. Ausstellungs-Buchung (doppelte Buchhaltung): Debitoren Soll = Total, Steuerkonto Haben = Steuer, Rundungskonto
       = Rundung, Ertrag Haben = Netto, Steuer- und Rundungszeile ohne Projekt/Termin;
    4. Kassenbuch (1.19 MW3): Summe der gebuchten Aufteilungen aller Zahlungen = Sollwert des beglichenen Betrags
       (fortlaufend; voll bezahlt = genau die Rechnung), jede Aufteilung = Summe ihrer Zahlung = ihre Buchungen."""
    failures = 0
    invoices = list(db.scalars(
        select(Invoice).where(
            Invoice.tenant_id == tenant_id, Invoice.status != "draft",
            (Invoice.vat_number.is_not(None)) | (Invoice.payable_rounding_rappen.is_not(None)),
        )
    ))
    books: dict[int, FinanceBook] = {}
    for invoice in invoices:
        if invoice.book_id not in books:
            books[invoice.book_id] = db.get(FinanceBook, invoice.book_id)
        try:
            ok = _invoice_consistent(db, invoice, books[invoice.book_id])
        except (TypeError, ValueError, KeyError):
            ok = False
        if not ok:
            failures += 1
    return failures


def _invoice_consistent(db: Session, invoice: Invoice, book: FinanceBook | None) -> bool:
    from app.models.entities import LedgerLine

    lines = list(db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == invoice.id)))
    rounding = invoice.payable_rounding_rappen
    if invoice.vat_number is not None:
        summary = invoice_math.vat_breakdown(
            [(int(line.amount_rappen), line.vat_rate_bp) for line in lines], int(invoice.vat_rounding_rappen or 0)
        )
        if (summary["groups"] != invoice.vat_breakdown or summary["net_rappen"] != invoice.net_rappen
                or summary["vat_rappen"] != invoice.vat_rappen):
            return False
        net, vat = summary["net_rappen"], summary["vat_rappen"]
        if not _credits_consistent(db, invoice):
            return False
    else:
        net, vat = sum(int(line.amount_rappen) for line in lines), 0
    if net + vat + (rounding or 0) != invoice.total_rappen:
        return False
    if rounding is not None and rounding != invoice_math.payable_rounding_rappen(net + vat):
        return False
    if invoice.ledger_entry_id is not None:
        rows = db.execute(
            select(LedgerLine.ledger_account_id, LedgerLine.debit_rappen, LedgerLine.credit_rappen, LedgerLine.project_id,
                   LedgerLine.event_id, LedgerAccount.template_key, LedgerAccount.kind)
            .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
            .where(LedgerLine.entry_id == invoice.ledger_entry_id, LedgerLine.tenant_id == invoice.tenant_id)
        ).all()
        special = {invoice.vat_account_id, invoice.rounding_account_id} - {None}
        receivables = sum(int(r.debit_rappen) - int(r.credit_rappen) for r in rows if r.template_key == "receivables")
        tax_rows = [r for r in rows if invoice.vat_account_id is not None and r.ledger_account_id == invoice.vat_account_id]
        tax = sum(int(r.credit_rappen) - int(r.debit_rappen) for r in tax_rows)
        rounding_rows = [r for r in rows if invoice.rounding_account_id is not None
                         and r.ledger_account_id == invoice.rounding_account_id]
        booked_rounding = sum(int(r.credit_rappen) - int(r.debit_rappen) for r in rounding_rows)
        income = sum(int(r.credit_rappen) - int(r.debit_rappen) for r in rows
                     if r.ledger_account_id not in special and r.template_key != "receivables")
        if (receivables != invoice.total_rappen or tax != vat or income != net
                or booked_rounding != int(rounding or 0)
                or any(r.project_id is not None or r.event_id is not None for r in tax_rows + rounding_rows)):
            return False
    if book is not None and book.method == "cashbook" and rounding is not None:
        return _cashbook_consistent(db, invoice)
    return True


def _cashbook_consistent(db: Session, invoice: Invoice) -> bool:
    """Fortlaufende Aufteilung im Kassenbuch: gebucht = Sollwert; jede gespeicherte Aufteilung = ihre Buchungen."""
    from app.models.entities import FinanceTransaction
    from app.services import invoice_service

    splits = invoice_service.payment_splits(db, invoice)
    booked = invoice_service._empty_split()
    settled = 0
    for payment, split in splits:
        if invoice_service.split_total(split) != int(payment.amount_rappen):
            return False
        if payment.transaction_ids:
            txs = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(payment.transaction_ids))))
            if len(txs) != len(set(payment.transaction_ids)):
                return False
            actual = invoice_service._empty_split()
            for tx in txs:
                rappen = int((tx.amount * 100).to_integral_value())
                if tx.category_id == invoice.vat_account_id:
                    actual["vat_rappen"] += rappen
                elif tx.category_id == invoice.rounding_account_id:
                    actual["rounding_rappen"] += rappen
                else:
                    actual["income"][tx.category_id] = actual["income"].get(tx.category_id, 0) + rappen
            if not invoice_service.split_is_zero(invoice_service.split_minus(actual, split)):
                return False
        booked = invoice_service.split_plus(booked, split)
        settled += int(payment.amount_rappen)
    target = invoice_service.cashbook_target(db, invoice, settled)
    return invoice_service.split_is_zero(invoice_service.split_minus(booked, target))


def _credits_consistent(db: Session, invoice: Invoice) -> bool:
    """Aufteilung jeder Gutschrift auf die Sätze (2060) kumuliert neu gerechnet = gespeichert. Gutschriften vor 2060
    (ohne Aufteilung) zählen nur als bisheriger Betrag."""
    from app.models.entities import InvoicePayment

    credits = list(db.scalars(
        select(InvoicePayment).where(InvoicePayment.invoice_id == invoice.id, InvoicePayment.source.in_(("credit", "write_off")))
        .order_by(InvoicePayment.created_at, InvoicePayment.id)
    ))
    before = 0
    for credit in credits:
        if credit.vat_breakdown is not None:
            try:
                groups, rounding = invoice_math.split_credit_by_rate(
                    int(credit.amount_rappen), list(invoice.vat_breakdown or []), int(invoice.payable_rounding_rappen or 0),
                    credited_before_rappen=before,
                )
            except (TypeError, ValueError):
                return False
            if groups != credit.vat_breakdown or rounding != credit.payable_rounding_rappen:
                return False
        before += int(credit.amount_rappen)
    return True


def run_consistency_job(db: Session) -> dict[str, int]:
    """Täglich je Mandant mit MWST-Rechnungen: Invarianten prüfen. Ein Fund lässt den Lauf fehlschlagen (Braucht
    Aufmerksamkeit); ändert nie Daten."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"tenants": 0, "invoices_failed": 0, "failed": 0}
    tenant_ids = sorted(set(db.scalars(select(Invoice.tenant_id).where(
        (Invoice.vat_number.is_not(None)) | (Invoice.payable_rounding_rappen.is_not(None))
    ).distinct())))
    db.rollback()
    affected = 0
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                failures = check_tenant(db, tenant_id)
                db.rollback()
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            continue
        stats["tenants"] += 1
        stats["invoices_failed"] += failures
        if failures:
            affected += 1
    if stats["invoices_failed"] or stats["failed"]:
        raise VatIntegrityError(
            f"MWST-Ausweis/Rundung: {stats['invoices_failed']} Abweichungen in {affected} Organisation(en), "
            f"{stats['failed']} Prüfung(en) fehlgeschlagen - nichts korrigiert"
        )
    return stats
