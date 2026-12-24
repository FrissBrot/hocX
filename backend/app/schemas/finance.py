from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

_CENTS = Decimal("0.01")


def _decimal_to_json_float(value: Decimal) -> float:
    """Quantizes to the DB's actual precision (Numeric(15,2)) before the JSON boundary, so a
    Decimal with stray extra digits (e.g. from any future intermediate computation) can't leak
    visible floating-point noise (like 3.499999999999998) into the API response instead of the
    clean 2-decimal value every caller expects."""
    return float(value.quantize(_CENTS, rounding=ROUND_HALF_UP))


# Decimal that serializes as a JSON number (float) so the frontend receives 3.50, not "3.50"
FinanceDecimal = Annotated[Decimal, PlainSerializer(_decimal_to_json_float, return_type=float, when_used="json")]


# Eingabegrenzen: Beträge passen in Numeric(15,2), Texte haben eine sinnvolle Länge. Sonst
# endeten zu grosse Werte als 400/500 aus der Datenbank statt als 422 mit Feldhinweis.
MAX_AMOUNT = Decimal("9999999999999.99")
# Obergrenze für Rappen-Beträge in Anfragen (wie Zahlungsauftrag; bleibt weit unter BIGINT)
MAX_RAPPEN = 99_999_999_999
AccountName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
CurrencyLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
AccountDescription = Annotated[str, StringConstraints(max_length=2000)]
TransactionDescription = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def _round_to_cents_non_zero(value: Decimal) -> Decimal:
    """Auf Rappen runden wie die Datenbank (Numeric(15,2), halbe Beträge weg von 0) und Beträge
    ablehnen, die dabei 0 ergeben (0, 0.004): sonst entstünde eine wertlose 0.00-Buchung."""
    rounded = value.quantize(_CENTS, rounding=ROUND_HALF_UP)
    if rounded == 0:
        raise ValueError("Der Betrag darf nicht 0 sein.")
    return rounded


AmountInput = Annotated[Decimal, Field(ge=-MAX_AMOUNT, le=MAX_AMOUNT), AfterValidator(_round_to_cents_non_zero)]
# Buchungsdatum wie Termine (1900-2999): sonst entstünden beim Anlegen der Geschäftsjahre (1.13)
# beliebig viele Jahre bzw. ein dauerhaftes «range_too_large».
TransactionDate = Annotated[date, Field(ge=date(1900, 1, 1), le=date(2999, 12, 31))]


class FinanceAccountCreate(BaseModel):
    name: AccountName
    # Ohne Angabe die Organisationswährung (tenant.finance_currency); eine andere Währung macht ein
    # Fremdwährungskonto (1.13), das in der Auswertung einen eigenen Abschnitt bekommt.
    currency_label: CurrencyLabel | None = None
    description: AccountDescription | None = None


class FinanceAccountUpdate(BaseModel):
    name: AccountName | None = None
    # Nur ohne Buchungen änderbar (409 currency_locked), siehe FinanceAccountCreate
    currency_label: CurrencyLabel | None = None
    # null bzw. "" leert die Beschreibung (Repository wertet model_fields_set aus)
    description: AccountDescription | None = None


class FinanceAccountRead(BaseModel):
    # Built via explicit keyword construction in FinanceRepository (balance/provisional
    # come from aggregate queries, not plain ORM attributes) - id is set from the account
    # row's public_id there directly.
    id: uuid.UUID
    name: str
    currency_label: str
    # Fremdwährungskonto (1.13): andere Währung als die Organisation - nicht für Bussen wählbar
    is_foreign_currency: bool = False
    description: str | None
    balance: FinanceDecimal
    provisional_balance: FinanceDecimal = Decimal(0)
    transaction_count: int
    created_at: datetime


class FinanceTransactionCreate(BaseModel):
    amount: AmountInput
    description: TransactionDescription
    transaction_date: TransactionDate
    protocol_id: uuid.UUID | None = None
    # Kategorie (1.13, Hauptbuch-Gegenkonto); ohne: «Übrige Einnahmen/Ausgaben»
    category_id: uuid.UUID | None = None
    # Termin (1.16): nur ein Termin, den die Person sieht (sonst 404 wie unbekannt)
    event_id: uuid.UUID | None = None
    # Aufgabenpaket als zweite, zum Termin orthogonale Kostenstelle (1.18, Paket 3b): nur ein
    # Aufgabenpaket, das die Person sieht (sonst 404 wie unbekannt). Unabhängig vom Termin wählbar.
    task_package_id: uuid.UUID | None = None
    # Projekt als dritte Kostenstelle (1.19 P3): nur ein sichtbares, nicht beendetes Projekt (sonst 404 wie
    # unbekannt). Einzige Quelle der Projektrechnung - wird nie aus dem Termin abgeleitet.
    project_id: uuid.UUID | None = None
    # Finanzbeschluss (1860): Bezug der Ausgabe zum Beschluss (nur im selben Buch, sonst 404)
    decision_id: uuid.UUID | None = None


class FinanceTransactionUpdate(BaseModel):
    amount: AmountInput | None = None
    description: TransactionDescription | None = None
    transaction_date: TransactionDate | None = None
    # Gesendet null = Kategorie entfernen (Repository wertet model_fields_set aus)
    category_id: uuid.UUID | None = None
    # Termin (1.16): gesendet null = Verknüpfung lösen; nicht gesendet = unverändert
    event_id: uuid.UUID | None = None
    # Aufgabenpaket (1.18, Paket 3b): gesendet null = Verknüpfung lösen; nicht gesendet = unverändert
    task_package_id: uuid.UUID | None = None
    # Projekt (1.19 P3): gesendet null = Verknüpfung lösen; nicht gesendet = unverändert
    project_id: uuid.UUID | None = None
    # Finanzbeschluss (1860): gesendet null = Bezug lösen; nicht gesendet = unverändert
    decision_id: uuid.UUID | None = None
    # Stand, von dem die Oberfläche ausging (Entscheid E12): weicht er ab, hat inzwischen jemand
    # anderes die Buchung geändert -> 409 «stale_version». Ohne Angabe wie bisher.
    lock_version: int | None = Field(default=None, ge=1)


class FinanceTransactionRead(BaseModel):
    # Built via explicit keyword construction (FinanceRepository._tx_read) - see
    # FinanceAccountRead's identical note.
    id: uuid.UUID
    account_id: uuid.UUID
    amount: FinanceDecimal
    description: str
    transaction_date: date
    protocol_id: uuid.UUID | None
    created_at: datetime
    # Cumulative account balance up to and including this transaction (chronological
    # order), computed server-side so pagination doesn't break the running total.
    # Only populated by list_transactions; single-transaction create/update responses
    # leave this None since it isn't cheap to recompute for one row in isolation.
    running_balance: FinanceDecimal | None = None
    # Gesperrte Buchung (nicht direkt änderbar): "fine_transaction" / "todo_fine_transaction"
    # (Name der Person in locked_detail) oder "protocol_finalized" (Protokollnummer).
    locked_reason: str | None = None
    locked_detail: str | None = None
    # 1.13: Betrag in Rappen (ganzzahlig, ohne Rundungsfragen), Kategorie, Storno-Verweise
    amount_rappen: int = 0
    category_id: uuid.UUID | None = None
    reversal_of_id: uuid.UUID | None = None
    reversed_by_id: uuid.UUID | None = None
    reversal_reason: str | None = None
    # Geschäftsjahr abgeschlossen: Buchung nur noch per Storno korrigierbar
    fiscal_year_closed: bool = False
    # Versionsprüfung beim Ändern (E12, FinanceTransactionUpdate.lock_version)
    lock_version: int = 1
    # Termin (1.16): ID immer; Titel/Datum nur, wenn die Person den Termin sieht
    # (finance_event_service.label_transactions), sonst null («Termin nicht sichtbar»)
    event_id: uuid.UUID | None = None
    event_title: str | None = None
    event_date: date | None = None
    # Aufgabenpaket (1.18, Paket 3b): ID immer; Name nur, wenn die Person das Aufgabenpaket sieht
    # (finance_task_package_service.label_transactions), sonst null («Aufgabenpaket nicht sichtbar»)
    task_package_id: uuid.UUID | None = None
    task_package_name: str | None = None
    # Projekt (1.19 P3): ID immer; Titel/Nummer nur, wenn die Person das Projekt sieht
    # (finance_project_service.label_transactions), sonst null («Projekt nicht sichtbar»)
    project_id: uuid.UUID | None = None
    project_title: str | None = None
    project_number: int | None = None
    # Belege (1.16): Anzahl der für die Person sichtbaren Belege (finance_receipt_service)
    receipt_count: int = 0
    # Finanzbeschluss (1860): Bezug der Ausgabe zum Beschluss (öffentliche ID)
    decision_id: uuid.UUID | None = None
    # Buchübergreifende Umbuchung (Paket 5, 1910): die beiden Beine teilen diese Gruppe. Gesetzt =
    # die Oberfläche storniert über die Umbuchung (beide Beine), nicht über das einzelne Storno.
    transfer_group: uuid.UUID | None = None
    # Gegenseite der Umbuchung (1.19 Finanz-Reste C2): Buch und Buchung des anderen Beins (Original, kein Storno),
    # für den Hinweis «Innentransfer ↔ Buch» mit Sprung ins andere Buch. Nur gesetzt bei transfer_group.
    transfer_counterpart_book_id: uuid.UUID | None = None
    transfer_counterpart_book_name: str | None = None
    transfer_counterpart_id: uuid.UUID | None = None
    # Budget-Warnung (1860, Entscheid 18.12.: warnen, nie blockieren): nur gesetzt, wenn die soeben
    # erfasste/änderte Buchung das (Beschluss-)Budget ihres Aufwandkontos übersteigt.
    budget_warning: BudgetWarning | None = None


class BudgetWarning(BaseModel):
    """Hinweis beim Buchen, dass ein Aufwandkonto sein beschlossenes/budgetiertes Jahresbudget
    übersteigt. Die Buchung bleibt gültig; die Oberfläche zeigt einen Warnhinweis mit dem Vermerk,
    dass ein Beschluss bzw. eine Erhöhung nötig ist. Beträge in Rappen."""

    account_id: uuid.UUID
    account_number: str | None = None
    account_name: str | None = None
    currency: str
    budget_rappen: int
    actual_rappen: int
    # Rest zum Budget (negativ = Überschreitung).
    remaining_rappen: int
    # True, wenn das Budget aus einem Finanzbeschluss stammt (Hinweis «Beschluss/Erhöhung nötig»).
    from_decision: bool


class FinancePeriodSummary(BaseModel):
    """Jahressicht eines Kontos (Kassenbericht in der App): Einnahmen, Ausgaben (negativ),
    Saldo am Anfang/Ende des Zeitraums und die Jahre mit Buchungen."""
    year: int | None
    income: FinanceDecimal
    expenses: FinanceDecimal
    net: FinanceDecimal
    opening_balance: FinanceDecimal
    closing_balance: FinanceDecimal
    transaction_count: int
    years: list[int]
    # 1.13: Geschäftsjahre mit Buchungen dieses Kontos (Auswahl über der Buchungsliste)
    fiscal_years: list["FiscalYearOption"] = []


class FiscalYearOption(BaseModel):
    id: uuid.UUID
    label: str
    start_date: date
    end_date: date
    status: Literal["open", "closed"]


FinancePeriodSummary.model_rebuild()


# ── Termine (1.16) ─────────────────────────────────────────────────────────────

class FinanceEventOption(BaseModel):
    """Eintrag der Termin-Auswahl an der Buchung (nur sichtbare Termine)."""
    id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None
    is_cancelled: bool
    # Projekt des Termins (1.19 P3), nur wenn die Person es sieht und es nicht beendet ist: Vorschlag für die
    # Kostenstelle «Projekt» an der Buchung (gespeichert wird nur, was die Person ausdrücklich wählt)
    project_id: uuid.UUID | None = None


class FinanceProjectOption(BaseModel):
    """Eintrag der Projekt-Auswahl an der Buchung (nur sichtbare, nicht beendete Projekte, 1.19 P3)."""
    id: uuid.UUID
    number: int
    title: str
    status: str


class FinanceTaskPackageOption(BaseModel):
    """Eintrag der Aufgabenpaket-Auswahl an der Buchung (nur sichtbare Aufgabenpakete, Paket 3b)."""
    id: uuid.UUID
    name: str
    is_active: bool


class EventSettlementAccount(BaseModel):
    """Abrechnung je Konto: Einnahmen, Ausgaben (negativ), Saldo und die Buchungen (Belege)."""
    account_id: uuid.UUID
    account_name: str
    currency_label: str
    income: FinanceDecimal
    expenses: FinanceDecimal
    net: FinanceDecimal
    transactions: list[FinanceTransactionRead]


class EventSettlementTotal(BaseModel):
    """Summe je Währung (Konten in anderen Währungen werden nicht umgerechnet)."""
    currency_label: str
    income: FinanceDecimal
    expenses: FinanceDecimal
    net: FinanceDecimal


class FinanceReceiptRead(BaseModel):
    """Beleg einer Buchung (1.16) oder einer Journalbuchung (F2). Inhalt nur über
    /finance/receipts/{id}/content|thumbnail. Genau eines von ``transaction_id`` / ``entry_id``."""
    id: uuid.UUID
    transaction_id: uuid.UUID | None = None
    # Journalbuchung (F2): Beleg hängt an einer ledger_entry statt an einer einfachen Buchung
    entry_id: uuid.UUID | None = None
    file_name: str
    mime_type: str | None
    size_bytes: int | None
    # pending (Virenprüfung läuft), clean, infected, error - nur «clean» ist abrufbar
    scan_status: str
    is_image: bool
    # Klassifizierung (K5): wirksame Stufe, Standard 1 «intern»
    classification: int
    created_at: datetime
    created_by_name: str | None = None
    # false an eingefrorenen Buchungen (Geschäftsjahr abgeschlossen, Storno, Protokoll abgeschlossen)
    deletable: bool = True


class FinanceReceiptRejected(BaseModel):
    name: str
    code: str | None = None
    params: dict = Field(default_factory=dict)


class FinanceReceiptUploadResult(BaseModel):
    created: list[FinanceReceiptRead]
    rejected: list[FinanceReceiptRejected]


class ReceiptScanResult(BaseModel):
    """Vorschläge aus der lokalen Beleg-OCR (1.18, Paket 8) - reine Vorbefüllung, nichts gespeichert.
    ``available`` False = lokale OCR-Engine fehlt. Jedes Feld kann leer sein (nichts erkannt); hocX
    rechnet/bucht, der Nutzer bestätigt/korrigiert - das Modell erfindet nichts."""
    model_config = ConfigDict(populate_by_name=True)
    available: bool = True
    amount_rappen: int | None = None
    # Feldname nicht ``date`` (würde den importierten Typ ``date`` überdecken); nach aussen «date».
    receipt_date: date | None = Field(default=None, alias="date")
    vendor: str | None = None


class EventSettlementReceiptsExport(BaseModel):
    """Belege der Abrechnung je Termin als AES-ZIP (SECURITY-RULES 4.4): Passwort im Body."""
    password: str = Field(min_length=12, max_length=200)


class EventSettlement(BaseModel):
    """Abrechnung eines Termins (1.16)."""
    event: FinanceEventOption
    accounts: list[EventSettlementAccount]
    totals: list[EventSettlementTotal]
    transaction_count: int


# ── Hauptbuch, Kategorien, Geschäftsjahre (1.13) ───────────────────────────────

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
CategoryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
CategoryNumber = Annotated[str, StringConstraints(strip_whitespace=True, max_length=12, pattern=r"^[0-9A-Za-z.\-]*$")]


class FinanceTransactionReverse(BaseModel):
    """Storno: Gegenbuchung mit Pflicht-Begründung; Datum heute (Schweizer Zeit)."""
    reason: Reason


class LedgerCategoryRead(BaseModel):
    id: uuid.UUID
    kind: str
    number: str | None
    # Eigener Name; ohne Name zeigt die Oberfläche die Übersetzung des template_key
    name: str | None
    template_key: str | None
    is_system: bool
    is_archived: bool
    usage_count: int


class LedgerCategoryCreate(BaseModel):
    name: CategoryName
    kind: Literal["income", "expense"]
    number: CategoryNumber | None = None


class LedgerCategoryUpdate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    number: CategoryNumber | None = None
    is_archived: bool | None = None


class LedgerTemplateApply(BaseModel):
    template: Literal["minimal", "youth"]


class FiscalYearRead(BaseModel):
    id: uuid.UUID
    label: str
    start_date: date
    end_date: date
    status: Literal["open", "closed"]
    closed_at: datetime | None
    reopened_at: datetime | None
    reopen_reason: str | None
    is_current: bool
    can_close: bool
    # 0880: rückwirkend mit heutigem Stichtag angelegt («angenommen»); offen und angenommen =
    # Beginn/Ende korrigierbar. closed_early: vor dem letzten Tag abgeschlossen.
    assumed: bool = False
    can_edit_range: bool = False
    closed_early: bool = False


class FiscalYearReopen(BaseModel):
    reason: Reason


class FiscalYearRangeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: TransactionDate
    end_date: TransactionDate


class FineRefund(BaseModel):
    """Busse zurückerstatten (1.13): Pflicht-Begründung, Gegenbuchung im offenen Jahr."""
    reason: Reason


class LedgerBalanceRow(BaseModel):
    account_id: uuid.UUID
    kind: str
    number: str | None
    name: str | None
    template_key: str | None
    # Geldkonto: Name des Kontos (Kasse, Bank)
    finance_account_name: str | None
    debit_rappen: int
    credit_rappen: int
    balance_rappen: int
    opening_rappen: int
    currency: str = ""


class LedgerCurrencySection(BaseModel):
    """Konten in einer anderen Währung als der Organisationswährung: eigene Summen, keine
    Umrechnung (0880)."""
    currency: str
    rows: list[LedgerBalanceRow]
    total_debit_rappen: int
    total_credit_rappen: int
    income_rappen: int
    expense_rappen: int
    result_rappen: int


class LedgerBalances(BaseModel):
    fiscal_year_id: uuid.UUID | None
    start_date: date | None
    end_date: date | None
    # Organisationswährung: rows und Summen gelten nur für sie
    currency: str = ""
    rows: list[LedgerBalanceRow]
    total_debit_rappen: int
    total_credit_rappen: int
    income_rappen: int
    expense_rappen: int
    result_rappen: int
    # Fremdwährungen je eigener Abschnitt
    foreign: list[LedgerCurrencySection] = []
    # Abgeschlossenes Jahr: Namen/Nummern aus dem beim Abschluss eingefrorenen Stand
    names_frozen: bool = False
