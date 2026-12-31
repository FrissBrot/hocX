"""Pydantic-Schemas der Rechnungen (F4, 1.18). Beträge als Rappen-Integer (Grundsatz F0).

Lesemodelle werden in der Route manuell zusammengebaut (``_read``); Schreibmodelle verbieten
zusätzliche Felder und prüfen Querbezüge im Validator (kuratierte ``ValueError``-Codes).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

InvoiceStatus = Literal["draft", "issued", "partially_paid", "paid", "cancelled", "credited", "written_off"]
ReferenceType = Literal["QRR", "SCOR", "NON"]
Currency = Literal["CHF", "EUR"]
RecipientKind = Literal["member", "partner_person", "partner_organization", "third_party"]

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Country = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2)]
Message = Annotated[str, StringConstraints(max_length=140)]
# Code eines Steuersatzes (1.19 MW), z. B. «normal»; Satz und Gültigkeit kommen aus den Buch-Einstellungen.
# Leistungsdatum (1.19 MW2): ab 2000 (ck_invoice_service_date)
ServiceDate = Annotated[date, Field(ge=date(2000, 1, 1))]
VatCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z0-9_]{1,32}$")]


class ThirdPartyRecipient(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: ShortText
    street: Annotated[str, StringConstraints(strip_whitespace=True, max_length=70)] = ""
    building_number: Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)] = ""
    postal_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)]
    town: Annotated[str, StringConstraints(strip_whitespace=True, max_length=35)]
    country: Country = "CH"
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    language: Literal["de", "en", "fr", "it"] = "de"


class InvoiceLineWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: ShortText
    quantity: Annotated[float, Field(gt=0, le=1_000_000)] = 1
    unit_rappen: Annotated[int, Field(ge=0, le=99_999_999_99)]
    income_account_id: uuid.UUID
    event_id: uuid.UUID | None = None
    # MWST-Satz der Position (1.19 MW, nur bei MWST-pflichtigem Buch); leer = ohne MWST
    vat_code: VatCode | None = None
    # Leistungs-Zeile aus der Verrechnung (1.19 P8): Menge und Satz kommen aus den Leistungen, nie vom Client
    billing_key: uuid.UUID | None = None


class DraftDeleted(BaseModel):
    released: int


class InvoiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_user_id: uuid.UUID | None = None
    # Rechnung an Geschäftspartner (1.19 GP3): dritter Empfängerweg neben Mitglied und Dritt-Adresse.
    recipient_partner_id: uuid.UUID | None = None
    third_party: ThirdPartyRecipient | None = None
    # «Betrifft Mitglied» (1.19 Design Nr. 54): nur mit Geschäftspartner, der bestätigt für dieses Mitglied zahlt
    subject_user_id: uuid.UUID | None = None
    currency: Currency = "CHF"
    message: Message | None = None
    event_id: uuid.UUID | None = None
    # Projekt als Kostenstelle (1.19 P3): fliesst beim Ausstellen/Zahlen auf die Ertrags-Buchungen; nur sichtbare,
    # nicht beendete Projekte (sonst 404). Nach dem Ausstellen eingefroren (HX006).
    project_id: uuid.UUID | None = None
    # Geplantes Rechnungsdatum (Entwurf); beim Ausstellen zu issue_date, Fallback heute.
    draft_issue_date: date | None = None
    # Leistungsdatum (1.19 MW2, optional): bestimmt bei MWST den Satz (Art. 115 MWSTG); ohne Angabe Rechnungsdatum
    service_date: ServiceDate | None = None
    lines: list[InvoiceLineWrite] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _one_recipient(self):
        if _recipient_count(self) != 1:
            raise ValueError("recipient_required")  # genau eines von recipient_user_id / recipient_partner_id / third_party
        return self


def _recipient_count(model) -> int:
    return sum(x is not None for x in (model.recipient_user_id, model.recipient_partner_id, model.third_party))


class InvoiceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_user_id: uuid.UUID | None = None
    recipient_partner_id: uuid.UUID | None = None
    third_party: ThirdPartyRecipient | None = None
    # «Betrifft Mitglied» setzen (``set_subject`` true; None hebt es auf) - nach einem Empfängerwechsel neu wählen
    subject_user_id: uuid.UUID | None = None
    set_subject: bool = False
    currency: Currency | None = None
    message: Message | None = None
    event_id: uuid.UUID | None = None
    clear_event: bool = False
    project_id: uuid.UUID | None = None
    clear_project: bool = False
    # Geplantes Rechnungsdatum (Entwurf). ``set_draft_issue_date`` true + None setzt es zurück.
    draft_issue_date: date | None = None
    set_draft_issue_date: bool = False
    # Leistungsdatum (1.19 MW2). ``set_service_date`` true + None setzt es zurück.
    service_date: ServiceDate | None = None
    set_service_date: bool = False
    lines: list[InvoiceLineWrite] | None = None

    @model_validator(mode="after")
    def _at_most_one_recipient(self):
        if _recipient_count(self) > 1:
            raise ValueError("recipient_ambiguous")  # höchstens ein Empfängerweg je Änderung
        return self


class IssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_date: date | None = None


class SendRequest(BaseModel):
    # Ziel ist immer die Empfängeradresse aus dem Snapshot; keine frei wählbare Adresse (Security).
    model_config = ConfigDict(extra="forbid")


class PaymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_rappen: Annotated[int, Field(gt=0, le=99_999_999_99)]
    paid_on: date
    finance_account_id: uuid.UUID
    note: Annotated[str, StringConstraints(max_length=200)] | None = None


class CreditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_rappen: Annotated[int, Field(gt=0, le=99_999_999_99)]
    reason: ShortText
    credit_date: date | None = None


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: ShortText


class CreditBalanceRead(BaseModel):
    """Guthaben eines Zahlers aus einer Überzahlung (1.19 Ü1-Ü5)."""
    id: uuid.UUID
    status: Literal["open", "refund_pending", "applied", "refunded", "kept", "voided"]
    amount_rappen: int
    currency: str
    payer_name: str
    source_invoice_id: uuid.UUID | None = None
    source_invoice_number: str | None = None
    applied_invoice_number: str | None = None
    refund_possible: bool = False
    # offene Rechnungen desselben Zahlers im Buch (Vorschlag zur Verrechnung, Ü2)
    suggested_invoices: list[dict] = Field(default_factory=list)
    created_at: datetime


class CreditBalanceListRead(BaseModel):
    credits: list[CreditBalanceRead]
    open_rappen: int = 0


class CreditApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_id: uuid.UUID


class CreditRefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: uuid.UUID


class CreditKeepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: ShortText | None = None


class WriteOffRequest(BaseModel):
    """Als Verlust ausbuchen bzw. Ausbuchung stornieren (1.19 M7), Grund Pflicht; Datum optional (Standard heute)."""
    model_config = ConfigDict(extra="forbid")
    reason: ShortText
    on: date | None = None


class WaiveFeesRequest(BaseModel):
    """Offene Mahngebühren erlassen (1.19 M2), Grund Pflicht."""
    model_config = ConfigDict(extra="forbid")
    reason: ShortText


class PrintRequest(BaseModel):
    # Sammeldruck: ausdrückliche Rechnungen ODER alle (ausgestellten) Rechnungen eines Beitragslaufs
    # (F5). Höchstens 500 Rechnungen je Datei; ``only_without_email`` druckt nur die ohne E-Mail
    # (für den Rest ist der Versand gelaufen).
    model_config = ConfigDict(extra="forbid")
    invoice_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    run_id: uuid.UUID | None = None
    only_without_email: bool = False


# --- Lesemodelle (in der Route zusammengebaut) -------------------------------------------------

class AddressRead(BaseModel):
    name: str
    address_extra: str = ""
    street: str = ""
    building_number: str = ""
    postal_code: str = ""
    town: str = ""
    country: str = "CH"


class InvoiceLineRead(BaseModel):
    id: uuid.UUID
    position: int
    description: str
    quantity: float
    unit_rappen: int
    amount_rappen: int
    income_account_id: uuid.UUID | None
    event_id: uuid.UUID | None
    vat_code: str | None = None
    # Satz-Schnappschuss in Basispunkten (8.1 % = 810); im Entwurf der am geplanten Datum gültige Satz
    vat_rate_bp: int | None = None
    # Leistungs-Zeile aus der Verrechnung (1.19 P8): time | charge; Menge/Satz/Betrag gesperrt
    billing_key: uuid.UUID | None = None
    billing_source: str | None = None


class InvoiceVatGroupRead(BaseModel):
    rate_bp: int | None  # None = ohne MWST
    net_rappen: int
    vat_rappen: int


class InvoiceVatRead(BaseModel):
    """MWST-Ausweis der Rechnung (1.19 MW): Total = Netto + Steuer + Rundung des Zahlbetrags, Aufstellung je Satz."""
    vat_number: str
    # Rundung der Steuer je Satz (1 | 5 Rappen)
    rounding_rappen: int
    net_rappen: int
    vat_rappen: int
    groups: list[InvoiceVatGroupRead]
    # Rundungsdifferenz des Zahlbetrags auf 5 Rappen (1.19 MW2, −2…+2; 0 bei Rechnungen vor 2060)
    payable_rounding_rappen: int = 0


class InvoicePaymentRead(BaseModel):
    id: uuid.UUID
    amount_rappen: int
    paid_on: date
    source: str
    auto: bool
    note: str | None
    created_at: datetime
    # Mahngebühren (1.19 M2): davon an Gebühren (OR 85, zuerst); Geldbetrag = amount_rappen + fee_rappen
    fee_rappen: int = 0


class InvoiceFeeRead(BaseModel):
    """Mahngebühr (charge) bzw. Erlass (waiver, negativ, mit Grund) einer Rechnung (1.19 M2)."""
    id: uuid.UUID
    kind: Literal["charge", "waiver"]
    amount_rappen: int
    fee_on: date
    level: int | None = None
    reason: str | None = None
    created_at: datetime


class InvoiceDeliveryRead(BaseModel):
    id: uuid.UUID
    channel: str
    status: str
    to_address: str
    attempts: int
    sent_at: datetime | None
    error_code: str | None
    created_at: datetime


class InvoiceRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    number: str | None
    status: InvoiceStatus
    recipient: AddressRead
    recipient_address_visible: bool
    recipient_has_address: bool
    # Empfängerart (1.19 GP3): member | partner_person | partner_organization | third_party
    recipient_kind: RecipientKind = "third_party"
    recipient_partner_id: uuid.UUID | None = None
    # «Betrifft Mitglied» (Zahler-Rechnung): ID und Name des Mitglieds
    subject_user_id: uuid.UUID | None = None
    subject_name: str | None = None
    dues_run_id: uuid.UUID | None = None
    creditor: AddressRead
    account: str
    account_type: str
    currency: str
    total_rappen: int
    paid_rappen: int
    open_rappen: int
    issue_date: date | None
    due_date: date | None
    draft_issue_date: date | None
    reference: str | None
    reference_type: ReferenceType
    message: str | None
    event_id: uuid.UUID | None
    # Projekt (1.19 P3): ID immer, Titel nur für sichtbare Projekte
    project_id: uuid.UUID | None = None
    project_title: str | None = None
    reminder_level: int
    # Mahnsperre (1.19 M-a): Grund und optional bis und mit Datum
    reminder_block_reason: str | None = None
    reminder_block_until: date | None = None
    # Mahnsperre über den Geschäftspartner (Zahler), gilt für alle seine Rechnungen
    partner_reminder_block_reason: str | None = None
    partner_reminder_block_until: date | None = None
    # MWST-Ausweis (1.19 MW); None = Rechnung ohne MWST
    vat: InvoiceVatRead | None = None
    # Leistungsdatum (1.19 MW2); None = Rechnungsdatum gilt
    service_date: date | None = None
    # Rundung des Zahlbetrags auf 5 Rappen (1.19 MW3, alle Rechnungen; 0 = keine bzw. Altbestand)
    payable_rounding_rappen: int = 0
    # Mahngebühren (1.19 M2): belastet − erlassen, davon bezahlt; offen ist in open_rappen enthalten
    fees_rappen: int = 0
    fees_paid_rappen: int = 0
    fees: list[InvoiceFeeRead] = Field(default_factory=list)
    # «Als Verlust ausbuchen» möglich (1.19 M7): offen, etwas offen, letzte Mahnstufe versendet
    write_off_allowed: bool = False
    # offene Guthaben desselben Zahlers (Vorschlag «Guthaben verrechnen», 1.19 Ü2): [{id, amount_rappen}]
    credit_suggestions: list[dict] = Field(default_factory=list)
    lines: list[InvoiceLineRead]
    # Beilage «Stundennachweis» (1.19 P8): None, full, no_persons
    timesheet_mode: str | None = None
    payments: list[InvoicePaymentRead]
    deliveries: list[InvoiceDeliveryRead]


DeliveryChannel = Literal["email", "print", "app"]


class InvoiceListItem(BaseModel):
    id: uuid.UUID
    number: str | None
    status: InvoiceStatus
    recipient_name: str
    currency: str
    total_rappen: int
    open_rappen: int
    issue_date: date | None
    due_date: date | None
    overdue: bool
    # Letzter Versandweg (E-Mail/Druck) bzw. «app», wenn die Rechnung nur in «Meine Rechnungen» steht.
    delivery_channel: DeliveryChannel | None = None


class InvoiceSummary(BaseModel):
    open_count: int
    open_rappen: int
    overdue_count: int
    overdue_rappen: int
    paid_count: int
    paid_rappen: int
    # Anzahl je Reiter in der Liste (Tab-Zähler): Schlüssel «all» und je Status.
    all_count: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)
    # MWST-Auswertung anbieten (1.19 MW2): Buch MWST-pflichtig oder mit ausgestellten MWST-Rechnungen
    vat_report_available: bool = False


class InvoiceRecipientOption(BaseModel):
    """Eine wählbare Empfängerperson im Rechnungs-Editor. Nur Name und Ja/Nein-Merkmale -
    nie Adress- oder E-Mail-Inhalte (die bleiben hinter ``participants.contact_details``)."""
    id: uuid.UUID
    display_name: str
    has_address: bool
    has_email: bool


class InvoiceListRead(BaseModel):
    invoices: list[InvoiceListItem]
    summary: InvoiceSummary


class InvoiceSettingsRead(BaseModel):
    qr_iban: str | None
    qr_iban_type: Literal["qr_iban", "iban", "none"]
    # Wirksame IBAN beim Ausstellen: Buch-IBAN, sonst IBAN der Organisationsangaben (qr_iban oben
    # bleibt nur der Wert des Buchs und wird nie mit dem Organisationswert gefüllt).
    effective_iban: str | None = None
    effective_iban_source: Literal["book", "organization", "none"] = "none"
    effective_iban_type: Literal["qr_iban", "iban", "invalid", "none"] = "none"
    effective_iban_error: str | None = None
    invoice_prefix: str | None
    payment_terms_days: int
    # Erinnerungs-Abstände (Tage nach Fälligkeit) des Buchs, damit der Editor die echten statt
    # fest verdrahteter Termine zeigt; höchstens zwei Stufen, aufsteigend.
    reminder_after_days: list[int] = Field(default_factory=list)
    # MWST-Ausweis je Buch (1.19 MW)
    vat: "VatSettingsRead | None" = None


class VatRateRead(BaseModel):
    code: str
    label: str
    rate_bp: int
    valid_from: date


class VatRateSuggestion(BaseModel):
    code: str
    rate_bp: int
    valid_from: date


class VatSettingsRead(BaseModel):
    enabled: bool
    vat_number: str | None
    vat_account_id: uuid.UUID | None
    rounding_rappen: int
    rates: list[VatRateRead]
    # Je Code der heute gültige Satz (Auswahl im Editor)
    current_rates: list[VatRateRead]
    # Vorschläge (CH-Sätze), keine festen Sätze
    suggestions: list[VatRateSuggestion]
    # «MWST abgerechnet bis» (2230): bis zu diesem Tag keine neuen MWST-wirksamen Belege
    settled_until: date | None = None


class VatRateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: VatCode
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    rate_bp: Annotated[int, Field(ge=0, le=10_000)]
    valid_from: date


class VatSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    vat_number: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None
    # Ohne Angabe: bisheriges Steuerkonto bzw. hocX legt «Geschuldete MWST» an
    vat_account_id: uuid.UUID | None = None
    rounding_rappen: Literal[1, 5] = 1
    rates: list[VatRateWrite] = Field(default_factory=list, max_length=50)
    # «MWST abgerechnet bis» (2230). Nur angewendet, wenn mitgeschickt (model_fields_set) - ältere Clients ändern es
    # nicht; null = Sperre aufheben (Lockerung: frische Bestätigung, finance.vat_settled_lower)
    settled_until: date | None = None


class InvoiceSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    qr_iban: Annotated[str, StringConstraints(strip_whitespace=True, max_length=34)] | None = None
    invoice_prefix: Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)] | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=365)] = 30
    # MWST (1.19 MW): None = unverändert
    vat: VatSettingsWrite | None = None

    @field_validator("invoice_prefix")
    @classmethod
    def _prefix_printable(cls, value: str | None) -> str | None:
        # Das Präfix steckt in Rechnungsnummer, Dateiname und Mail-Betreff: keine Steuerzeichen
        if value is not None and not value.isprintable():
            raise ValueError("Das Präfix darf keine Steuerzeichen oder Zeilenumbrüche enthalten.")
        return value


class MyInvoiceRead(BaseModel):
    id: uuid.UUID
    number: str | None
    status: InvoiceStatus
    currency: str
    # Leer, wenn die Rechnung die Person nur betrifft (ein Zahler erhält sie, 1.19 GP4, E3 a)
    total_rappen: int | None
    open_rappen: int | None
    issue_date: date | None
    due_date: date | None
    paid_on: date | None
    # Nur «betrifft mich»: Stand offen (issued) / bezahlt (paid), ohne Nummer, Betrag, PDF
    concerns_only: bool = False
    # Bezeichnung (1.19, Mockup Nr. 57): Titel des Beitragslaufs oder erste Position, nie Angaben des Zahlers
    label: str | None = None


class MemberInvoiceRead(BaseModel):
    """Rechnung, die ein Mitglied betrifft (1.19 Personenseite «Beiträge und Rechnungen», Mockup Nr. 96),
    auch wenn sie an seinen Zahler ging."""

    id: uuid.UUID
    book_id: uuid.UUID | None
    number: str | None
    label: str | None
    status: InvoiceStatus
    currency: str
    total_rappen: int
    open_rappen: int
    issue_date: date | None
    due_date: date | None
    paid_on: date | None
    # An einen Zahler (Geschäftspartner) statt ans Mitglied; Name nur mit partners.read
    to_payer: bool
    payer_name: str | None = None


class MemberInvoiceList(BaseModel):
    items: list[MemberInvoiceRead]
    open_rappen: int
    currency: str


class VatReportRowRead(BaseModel):
    rate_bp: int | None  # None = Positionen ohne MWST
    invoiced_net_rappen: int
    invoiced_vat_rappen: int
    credited_net_rappen: int
    credited_vat_rappen: int
    net_rappen: int
    vat_rappen: int


class VatReportRead(BaseModel):
    """MWST je Satz im Zeitraum (1.19 MW2): Rechnungen nach Rechnungsdatum, Gutschriften/Storno nach ihrem Datum.
    Keine MWST-Abrechnung."""
    book_id: uuid.UUID
    currency: str
    date_from: date
    date_to: date
    rows: list[VatReportRowRead]
    net_rappen: int
    vat_rappen: int
    total_rappen: int
    invoice_count: int
    credit_count: int
    # «MWST abgerechnet bis» des Buchs (Anzeige in der Auswertung)
    settled_until: date | None = None
    # Vorsteuer aus Lieferantenrechnungen im Zeitraum (erfasst − gemindert/storniert, nach MWST-Datum; 1.19 Design
    # Nr. 126). None ohne Feature Geschäftspartner (keine Lieferantenrechnungen).
    input_vat_rappen: int | None = None


InvoiceSettingsRead.model_rebuild()



class ReminderPrintRequest(BaseModel):
    """Sammel-PDF der Mahnschreiben für den Briefversand (1.19 M-b)."""

    model_config = ConfigDict(extra="forbid")
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
